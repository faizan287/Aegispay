"""Feature extraction: turn the tables into one row of facts per payment.

The one rule: a payment may only use what was known when it was REQUESTED.
Later invoices, bank changes and verifications are invisible to it. Using them would give great
results in testing and fail in real life. tests/test_features.py enforces this.

A blank (NaN) means "cannot be known", never "fine".
"""
import re
from pathlib import Path

import numpy as np
import pandas as pd

from .baseline import RECENT_FEW, trusted_normal, usual_swing
from .mapping import FIELDS, apply, read_csv

DAY = np.timedelta64(1, "D")
NONE = (np.array([], object), np.array([], "datetime64[us]"), np.array([], "datetime64[us]"))
HISTORY_NEEDED = 3          # fewer earlier payments than this: do not judge the vendor on history
RECENT = 10                 # "recent normal" = the last 10 payments
OLD_DAYS = 90               # "old normal" = payments more than 90 days ago, so a slow rise stays visible
SPLIT_DAYS = 7              # invoices this close together may be one bill in pieces
CONTACT_DAYS = 7            # a contact changed this close before a bank change is suspicious
TRUST_DAYS = 30             # a contact must be verified and at least this old to be trusted

# What each feature means, in the words a reviewer will read.
MEANING = {
    "amount": "payment amount",
    "amount_vs_recent": "amount divided by the vendor's recent normal amount",
    "amount_vs_old": "amount divided by the vendor's normal amount from over 90 days ago",
    "amount_vs_trusted": "amount divided by the vendor's trusted normal, which can only move slowly",
    "drift_vs_trusted": "typical size of the latest payments divided by the vendor's trusted normal",
    "drift_vs_swing": "that rise, compared with how much this vendor's amounts normally jump around",
    "paid_vs_invoiced": "payment amount divided by invoice amount",
    "history_count": "earlier payments to this vendor",
    "vendor_age_days": "days since the vendor was registered",
    "vendor_kyc": "vendor identity verified (1 = yes)",
    "payments_last_7d": "other payments requested for this vendor in the last 7 days",
    "frequency_vs_normal": "payments in the last 7 days compared with the vendor's normal week",
    "has_po": "invoice has a purchase order (1 = yes)",
    "po_over_pct": "percent this invoice is above the PO amount",
    "po_total_over_pct": "percent all invoices so far are above the PO amount",
    "price_over_pct": "percent the unit price is above the PO price",
    "quantity_over_pct": "percent the quantity is above the PO quantity",
    "po_wrong_vendor": "PO belongs to another vendor or does not exist (1 = yes)",
    "dup_exact": "same invoice number already received (1 = yes)",
    "dup_similar": "almost the same invoice number already received (1 = yes)",
    "dup_same_bill": "same amount already billed, and no separate order explains it (1 = yes)",
    "split_total_vs_limit": "total of the pieces divided by the approval limit",
    "split_count": "possible pieces: invoices within 7 days on the same PO, or all without a PO",
    "split_suspect": "each piece is under the limit but together they are over it (1 = yes)",
    "bank_unknown": "destination account is not registered for this vendor (1 = yes)",
    "bank_changed": "destination account is not the vendor's first account (1 = yes)",
    "bank_age_days": "days since the destination account was added",
    "bank_unverified": "destination account was not verified at request time (1 = yes)",
    "bank_first_use": "first payment to this account (1 = yes)",
    "bank_shared": "account is also registered to another vendor (1 = yes)",
    "contact_changed_near_bank": "phone or email changed in the week before the bank change (1 = yes)",
    "trusted_channels": "phone/email contacts that are safe to confirm with",
    "odd_hour": "requested between 9 PM and 5 AM (1 = yes)",
    "weekend": "requested on a weekend (1 = yes)",
    "days_since_received": "days between receiving the invoice and requesting payment",
}


def load(folder):
    """Load a folder of files that already use AegisPay's column names."""
    tables = {}
    for t, fields in FIELDS.items():
        if (path := Path(folder) / f"{t}.csv").exists():
            raw = read_csv(path)
            tables[t], bad = apply(raw, t, {f: f for f in fields if f in raw})
            if len(bad):
                raise ValueError(f"{path}: {len(bad)} unusable rows, first reason: {bad.reject_reason.iloc[0]}")
    return tables


def plain_number(s):
    """'INV-00813', 'inv813' and 'INV-OO813A' all become 'INV813', so small edits do not hide a duplicate."""
    s = re.sub(r"[^A-Z0-9]", "", str(s).upper())
    s = re.sub(r"(?<=[0-9O])O|O(?=[0-9O])", "0", s)       # letter O next to digits is a zero
    s = re.sub(r"(?<=\d)[A-Z]$", "", s)                   # one letter added at the end
    return re.sub(r"(?<!\d)0+(?=\d)", "", s)              # leading zeros


def join_payments(tables):
    """One row per payment with its invoice. A flat file without a payments table also works.
    Invoices that arrived but have no payment request yet are kept (payment_id is blank), because
    they still matter for spotting duplicates and splits."""
    inv = tables["invoices"].copy()
    if "invoice_id" not in inv:
        inv["invoice_id"] = [f"row{i}" for i in inv.index]
    inv["seq"] = np.arange(len(inv))
    if "received_at" not in inv:
        inv["received_at"] = inv["invoice_date"]
    inv["received_at"] = inv["received_at"].fillna(inv["invoice_date"])
    if "payments" in tables:
        d = tables["payments"].rename(columns={"amount": "paid"}).merge(
            inv.drop(columns=["requested_at", "destination_account", "destination_ifsc"], errors="ignore"),
            on="invoice_id", how="outer", validate="many_to_one")
        if d["seq"].isna().any():
            raise ValueError(f"{d['seq'].isna().sum()} payments have no matching invoice")
        if "payment_id" not in d:
            d["payment_id"] = d["invoice_id"].where(d["requested_at"].notna())
    else:
        d = inv.assign(paid=inv["amount"])
        if "requested_at" not in d:
            d["requested_at"] = d["received_at"]
        d["requested_at"] = d["requested_at"].fillna(d["received_at"])
        d["payment_id"] = d["payment_id"] if "payment_id" in d else d["invoice_id"]
    for c in ("po_id", "invoice_number", "destination_account"):
        d[c] = d[c].astype(object).where(d[c].notna(), None) if c in d else None
    for c in ("quantity", "unit_price", "po_amount"):
        if c not in d:
            d[c] = np.nan
    return d.sort_values(["requested_at", "seq"], kind="stable").reset_index(drop=True)


def by_vendor(t, key):
    """{vendor: (key, added_at, verified_at)} in time order, as plain arrays because they are read once per payment."""
    if t is None:
        return None
    t = t.sort_values("added_at", kind="stable")
    if "verified_at" not in t:
        t = t.assign(verified_at=pd.NaT)
    return {v: (g[key].to_numpy(object), g["added_at"].to_numpy("datetime64[us]"), g["verified_at"].to_numpy("datetime64[us]"))
            for v, g in t.groupby("vendor_id")}


def ratio(a, b):
    return a / b if b and b > 0 else np.nan


def over(a, b):
    return 100 * (ratio(a, b) - 1)


def arrays(g):
    """One vendor's payments as plain arrays, which are much faster to read than a table."""
    c = {k: g[k].to_numpy() for k in ("amount", "paid", "requested_at", "received_at", "seq", "invoice_id", "po_id",
                                      "invoice_number", "invoice_date", "destination_account", "quantity", "unit_price", "po_amount")}
    # Payments that were held, blocked or rejected never teach the system what is normal.
    refused = g["status"].isin(["HELD", "BLOCKED", "REJECTED"]).to_numpy() if "status" in g else None
    c["trusted"] = trusted_normal(c["paid"], c["requested_at"], refused)
    c["plain"] = np.array([plain_number(n) if n else None for n in c["invoice_number"]], dtype=object)
    return c


def split_table(tables, approval_limit):
    """Only the facts that depend on the approval limit, for trying out another limit quickly."""
    rows = {}
    for _, g in join_payments(tables).groupby("vendor_id", sort=False):
        c = arrays(g)
        rows.update({pid: split_facts(c, i, approval_limit) for i, pid in enumerate(g["payment_id"]) if not pd.isna(pid)})
    return pd.DataFrame.from_dict(rows, orient="index").astype(float)


def build(tables, approval_limit=100_000, vendors=None):
    """Facts for every payment (or only for some vendors). Returns a table indexed by payment_id."""
    d = join_payments(tables)
    if vendors is not None:
        d = d[d.vendor_id.isin(vendors)]
    pos = tables.get("purchase_orders")
    pos = {r["po_id"]: r for r in pos.to_dict("records")} if pos is not None else None
    ven = tables.get("vendors")
    ven = {r["vendor_id"]: r for r in ven.to_dict("records")} if ven is not None else {}
    acc, con = tables.get("vendor_bank_accounts"), tables.get("vendor_contacts")
    acc_of, con_of = by_vendor(acc, "account_number"), by_vendor(con, "channel")
    owners = acc.groupby("account_number")[["vendor_id", "added_at"]].apply(lambda g: g.values.tolist()).to_dict() if acc is not None else {}

    asked = d.requested_at.dropna()
    has_clock = bool((asked != asked.dt.normalize()).any())       # dates without a time say nothing about odd hours
    rows = []
    for vendor, g in d.groupby("vendor_id", sort=False):
        c = arrays(g)
        a, k = (acc_of or {}).get(vendor, NONE), (con_of or {}).get(vendor, NONE)
        for i, pid in enumerate(g["payment_id"]):
            if pd.isna(pid):
                continue
            f = {"payment_id": pid}
            f.update(amount_facts(c, i))
            f.update(vendor_facts(ven.get(vendor), c, i))
            f.update(po_facts(c, i, pos, vendor))
            f.update(duplicate_facts(c, i, f.get("po_total_over_pct", np.nan)))
            f.update(split_facts(c, i, approval_limit))
            if acc_of is not None and c["destination_account"][i]:
                f.update(bank_facts(c, i, a, k, vendor, owners, con_of is not None))
            f.update(time_facts(c, i, has_clock))
            rows.append(f)
    out = pd.DataFrame(rows).set_index("payment_id")
    return out.reindex(columns=list(MEANING)).astype(float).loc[d.payment_id.dropna()]


def amount_facts(c, i):
    now = c["requested_at"][i]
    n = np.searchsorted(c["requested_at"], now)           # payments requested strictly earlier
    past, when = c["paid"][:n], c["requested_at"][:n]
    old = past[when < now - OLD_DAYS * DAY]
    trusted = c["trusted"][n - 1] if n else np.nan
    drift = ratio(np.median(np.append(past[-RECENT_FEW + 1:], c["paid"][i])), trusted)
    return {"amount": c["paid"][i],
            "amount_vs_recent": ratio(c["paid"][i], np.median(past[-RECENT:])) if n >= HISTORY_NEEDED else np.nan,
            "amount_vs_old": ratio(c["paid"][i], np.median(old)) if len(old) >= HISTORY_NEEDED else np.nan,
            "amount_vs_trusted": ratio(c["paid"][i], trusted),
            "drift_vs_trusted": drift,
            "drift_vs_swing": np.log(drift) / usual_swing(past) if drift > 0 else np.nan,
            "paid_vs_invoiced": ratio(c["paid"][i], c["amount"][i])}


def vendor_facts(v, c, i):
    now = c["requested_at"][i]
    n = np.searchsorted(c["requested_at"], now)
    when = c["requested_at"][:n]
    week = int((when >= now - 7 * DAY).sum())
    f = {"history_count": n, "payments_last_7d": week}
    before = when[when < now - 7 * DAY]
    if len(before) >= HISTORY_NEEDED:
        weeks = max((now - before[0]) / DAY / 7 - 1, 1)
        f["frequency_vs_normal"] = (week + 1) / (len(before) / weeks + 1)     # +1 keeps rare vendors sensible
    if v:
        if pd.notna(v.get("registered_at")):
            f["vendor_age_days"] = (now - np.datetime64(v["registered_at"])) / DAY
        if pd.notna(v.get("kyc_verified")):
            f["vendor_kyc"] = float(str(v["kyc_verified"]).strip().lower() in ("true", "1", "yes", "y", "verified"))
    return f


def earlier(c, i):
    """Other invoices of this vendor that arrived before this one."""
    r = c["received_at"]
    return ((r < r[i]) | ((r == r[i]) & (c["seq"] < c["seq"][i]))) & (c["invoice_id"] != c["invoice_id"][i])


def first_of_each_invoice(c, mask):
    """An invoice with two payments must be counted once."""
    idx = np.flatnonzero(mask)
    return idx[np.unique(c["seq"][idx], return_index=True)[1]]


def po_facts(c, i, pos, vendor):
    po, f = c["po_id"][i], {}
    if pos is None and np.isnan(c["po_amount"][i]):
        return {"has_po": float(po is not None)} if any(p is not None for p in c["po_id"]) else {}
    f["has_po"] = float(po is not None)
    if po is None and np.isnan(c["po_amount"][i]):
        return f
    p = (pos or {}).get(po)
    if pos is not None:
        f["po_wrong_vendor"] = float(p is None or p["vendor_id"] != vendor)
    approved = p["approved_amount"] if p else c["po_amount"][i]
    same = first_of_each_invoice(c, earlier(c, i) & (c["po_id"] == po)) if po is not None else []
    f["po_over_pct"] = over(c["amount"][i], approved)
    f["po_total_over_pct"] = over(c["amount"][i] + c["amount"][same].sum(), approved)
    if p:
        f["price_over_pct"] = over(c["unit_price"][i], p.get("unit_price", np.nan))
        f["quantity_over_pct"] = over(c["quantity"][i], p.get("quantity", np.nan))
    return f


def duplicate_facts(c, i, po_total_over):
    before = earlier(c, i)
    same_amount = before & (np.abs(c["amount"] - c["amount"][i]) < .01)
    po, number = c["po_id"][i], c["invoice_number"][i]
    # The same amount alone proves nothing: equal part-deliveries and repeat orders are normal. It is the same
    # BILL if the number matches too, or its PO is now billed beyond its amount, or no separate POs explain it.
    same_number = c["plain"] == c["plain"][i] if number else np.zeros(len(before), bool)
    overbilled = (c["po_id"] == po) & (po_total_over > 1)
    unexplained = (c["invoice_date"] == c["invoice_date"][i]) & (np.array([x is None for x in c["po_id"]]) | (po is None))
    f = {"dup_same_bill": float((same_amount & (same_number | overbilled | unexplained)).any())}
    if c["invoice_number"][i]:
        exact = before & (c["invoice_number"] == c["invoice_number"][i])
        f["dup_exact"] = float(exact.any())
        f["dup_similar"] = float((before & (c["plain"] == c["plain"][i]) & ~exact).any())
    return f


def split_facts(c, i, limit):
    known = c["received_at"] <= c["requested_at"][i]
    near = np.abs(c["received_at"] - c["received_at"][i]) <= SPLIT_DAYS * DAY
    # Bills with their own approved POs are separate purchases. Pieces share one PO, or have none.
    po = c["po_id"][i]
    pieces = c["po_id"] == po if po is not None else np.array([x is None for x in c["po_id"]])
    amounts = c["amount"][first_of_each_invoice(c, known & near & pieces | (np.arange(len(near)) == i))]
    small = amounts[amounts < limit]
    return {"split_total_vs_limit": amounts.sum() / limit, "split_count": len(amounts),
            "split_suspect": float(c["amount"][i] < limit and len(small) > 1 and small.sum() > limit)}


def bank_facts(c, i, a, k, vendor, owners, have_contacts):
    now, number = c["requested_at"][i], c["destination_account"][i]
    f = {"bank_first_use": float(not (c["destination_account"][:np.searchsorted(c["requested_at"], now)] == number).any()),
         "bank_shared": float(any(v != vendor and added <= now for v, added in owners.get(number, [])))}
    numbers, added_at, verified_at = (x[a[1] <= now] for x in a)
    mine = np.flatnonzero(numbers == number)
    f["bank_unknown"] = float(len(mine) == 0)
    if len(mine) == 0:
        return f | {"bank_unverified": 1.0, "bank_changed": 1.0}
    last = mine[-1]
    f["bank_changed"] = float(last > 0)
    f["bank_age_days"] = (now - added_at[last]) / DAY
    f["bank_unverified"] = float(not verified_at[last] <= now)        # also true when never verified (NaT)
    if have_contacts:
        channel, when, checked = (x[k[1] <= now] for x in k)
        near = (when <= added_at[last]) & (when >= added_at[last] - CONTACT_DAYS * DAY)
        replaced = np.array([ch in channel[:n] for n, ch in enumerate(channel)], bool)
        current = np.array([ch not in channel[n + 1:] for n, ch in enumerate(channel)], bool)
        f["contact_changed_near_bank"] = float(last > 0 and (near & replaced).any())
        f["trusted_channels"] = float((current & (checked <= now) & (when <= now - TRUST_DAYS * DAY)).sum())
    return f


def time_facts(c, i, has_clock):
    now = c["requested_at"][i].item()
    f = {"weekend": float(now.weekday() >= 5), "days_since_received": (c["requested_at"][i] - c["received_at"][i]) / DAY}
    if has_clock:
        f["odd_hour"] = float(now.hour >= 21 or now.hour < 5)
    return f


if __name__ == "__main__":
    import sys
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "data/generated")
    out = build(load(folder))
    out.to_csv(folder / "features.csv")
    print(f"{len(out)} payments, {out.shape[1]} features, saved to {folder / 'features.csv'}")
