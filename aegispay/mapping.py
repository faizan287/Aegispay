"""Column mapping: read somebody else's CSV as AegisPay data.

    raw   = read_csv("bills.csv")
    found = suggest(raw, "invoices")          # guesses, for a human to confirm or correct
    good, rejected = apply(raw, "invoices", {"amount": "Bill_Amt", ...})   # the CONFIRMED mapping
    checks({"invoices": good})                # which fraud checks this data can support

suggest() never changes data, and apply() never guesses a column.
"""
import csv
import json
import re
import sys
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from scipy.optimize import linear_sum_assignment

FIELDS = json.loads((Path(__file__).parent / "fields.json").read_text(encoding="utf-8"))
SHORT = {"amt": "amount", "inv": "invoice", "no": "number", "num": "number", "nbr": "number", "acct": "account",
         "acc": "account", "ac": "account", "dt": "date", "qty": "quantity", "vend": "vendor", "ven": "vendor",
         "supp": "supplier", "sup": "supplier", "ref": "reference", "val": "value", "desc": "description",
         "purch": "purchase", "ord": "order", "pmt": "payment", "pymt": "payment", "tot": "total", "purchasing": "purchase", "sl": "serial", "sr": "serial"}
CONFIDENT, POSSIBLE, MARGIN = 88, 60, 8


class MappingError(ValueError):
    """The mapping cannot be used as given; the message says what the user must decide."""


def read_csv(path):
    """Read everything as text: numbers would lose leading zeros in IDs and account numbers."""
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return read_text(text)


def read_text(text):
    head = text[:20000].splitlines()[0] if text.strip() else ""
    sep = max(",;\t|", key=head.count)
    df = pd.read_csv(StringIO(text), sep=sep, dtype=str, quoting=csv.QUOTE_MINIMAL, skipinitialspace=True)
    df.columns = [str(c).strip() for c in df.columns]
    return df


# ---------- reading values ----------
def to_amount(s):
    """'₹1,20,000.50', 'EUR 1.234,56' and '(500)' to numbers. Unreadable values become NaN."""
    t = s.astype("string").str.strip()
    negative = t.str.fullmatch(r"\(.*\)|.*-", na=False)
    t = t.str.replace(r"(?i)^(rs\.?|inr|usd|eur|gbp)|(rs\.?|inr|usd|eur|gbp)$|[₹$€£()\s]|-$", "", regex=True)
    comma_decimal = t.str.contains(r",\d{1,2}$", na=False).sum() > t.str.contains(r"\.\d{1,2}$", na=False).sum()
    t = t.str.replace(".", "", regex=False).str.replace(",", ".", regex=False) if comma_decimal else t.str.replace(",", "", regex=False)
    t = t.where(t.str.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)", na=False))
    n = pd.to_numeric(t, errors="coerce").astype(float)
    return n.where(~negative, -n)


def to_date(s, day_first=None):
    """Parse dates. 03/04/2025 is 3 April or 4 March, so if no row settles it the user must say."""
    t = s.astype("string").str.strip()
    parts = t.str.extract(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)(.*)$")
    slash = parts[0].notna()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[us]")
    rest = t[~slash & t.str.contains(r"\d", na=False) & ~t.str.fullmatch(r"[\d.,]+", na=False)]
    if t[~slash].str.fullmatch(r"(19|20)\d{6}", na=False).any():               # 20250131, as SAP exports it
        c = t[t.str.fullmatch(r"(19|20)\d{6}", na=False)]
        out[c.index] = pd.to_datetime(c, format="%Y%m%d", errors="coerce")
    if len(rest):
        out[rest.index] = pd.to_datetime(rest, format="mixed", errors="coerce", utc=True).dt.tz_localize(None).astype("datetime64[us]")
    if slash.any():
        a, b = parts.loc[slash, 0].astype(int), parts.loc[slash, 1].astype(int)
        if day_first is None:
            if (a > 12).any() == (b > 12).any():
                why = "mixes day/month and month/day" if (a > 12).any() else "could be day/month or month/day"
                raise MappingError(f"Column '{s.name}' {why} (example: {t[slash].iloc[0]}). Choose day_first=True or False.")
            day_first = bool((a > 12).any())
        d, m = (a, b) if day_first else (b, a)
        y = parts.loc[slash, 2].astype(int)
        y = y.where(y > 99, y + 2000)
        iso = y.astype(str) + "-" + m.astype(str).str.zfill(2) + "-" + d.astype(str).str.zfill(2) + parts.loc[slash, 3].fillna("")
        out[iso.index] = pd.to_datetime(iso, format="mixed", errors="coerce", utc=True).dt.tz_localize(None).astype("datetime64[us]")
    return out


def looks_like(s, kind):
    """Share of filled values that fit the kind."""
    s = s.dropna().head(500)
    if s.empty:
        return 0.0
    if kind == "amount":
        t = s.str.strip()
        if len(t) > 20 and t.str.fullmatch(r"\d{8,}").all() and t.str.len().nunique() == 1:
            return 0.0                                    # long whole numbers of equal length are IDs, not money
        return to_amount(s).notna().mean()
    if kind == "date":
        return max(to_date(s, day_first=d).notna().mean() for d in (True, False))
    if kind == "id":                                      # an ID is not a sentence and not a timestamp
        return 1 - max((s.str.count(" ") > 2).mean(), s.str.contains(r"\d{1,2}:\d{2}").mean())
    if kind == "account":                                 # bank accounts and bank codes have no decimals
        return s.str.replace(r"[\s-]", "", regex=True).str.fullmatch(r"(?=.*\d)[A-Za-z0-9]{6,34}|\d(\.\d+)?[eE]\+\d+").mean()
    return 1.0


# ---------- suggesting ----------
def words(name):
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name))
    return " ".join(SHORT.get(w, w) for w in re.sub(r"[^a-z0-9]+", " ", name.lower().replace("#", " number ")).split())


def suggest(df, table):
    """Best column for each field, with a 0-100 score and a status:
    'confident', 'review' (a person must look) or 'missing'."""
    fields = FIELDS[table]
    score = np.zeros((len(fields), len(df.columns)))
    for i, spec in enumerate(fields.values()):
        for j, col in enumerate(df.columns):
            name = max(fuzz.token_sort_ratio(words(col), words(n)) for n in spec["names"])
            if name >= 45:
                fit = looks_like(df[col], spec["kind"])
                score[i, j] = name if fit >= .8 else 0    # wrong kind of values rules a column out
    # Each column is used once and the best total wins; required fields get first pick of similar columns.
    need = np.array([[10 if s.get("required") else 0] for s in fields.values()])
    rows, cols = linear_sum_assignment(-(score + need * (score >= POSSIBLE)))
    chosen = dict(zip(rows, cols))
    out = []
    for i, (field, spec) in enumerate(fields.items()):
        j = chosen.get(i)
        s = score[i, j] if j is not None else 0
        others = [score[i, k] for k in range(len(df.columns)) if k != j]
        rival = max(others, default=0)
        status = "missing" if s < POSSIBLE else "confident" if s >= CONFIDENT and s - rival >= MARGIN else "review"
        out.append(dict(field=field, required=spec.get("required", False), status=status,
                        column=df.columns[j] if s >= POSSIBLE else None, score=round(float(s)),
                        example=df[df.columns[j]].dropna().iloc[0] if s >= POSSIBLE else None))
    return pd.DataFrame(out)


def candidates(df, table, field, used=()):
    """Unused columns whose VALUES could fit a field, to show when no name matched."""
    kind = FIELDS[table][field]["kind"]
    return [c for c in df.columns if c not in used and looks_like(df[c], kind) >= .8]


# ---------- applying a confirmed mapping ----------
def apply(df, table, mapping, day_first=None):
    """Convert to AegisPay's columns. Returns (good rows, rejected rows with the reason)."""
    fields = FIELDS[table]
    mapping = {f: c for f, c in mapping.items() if c}
    if bad := set(mapping) - set(fields):
        raise MappingError(f"Unknown fields for {table}: {sorted(bad)}")
    if bad := set(mapping.values()) - set(df.columns):
        raise MappingError(f"Columns not in the file: {sorted(bad)}")
    if len(set(mapping.values())) < len(mapping):
        raise MappingError("The same column is mapped to two fields.")
    if bad := [f for f, s in fields.items() if s.get("required") and f not in mapping]:
        raise MappingError(f"Required fields without a column: {bad}")

    out, reason = pd.DataFrame(index=df.index), pd.Series("", index=df.index)
    for field, col in mapping.items():
        kind, raw = fields[field]["kind"], df[col].str.strip().replace("", pd.NA)
        val = to_amount(raw) if kind == "amount" else to_date(raw, day_first) if kind == "date" else raw
        reason[raw.notna() & val.isna()] += f"unreadable {field}; "
        if fields[field].get("required"):
            reason[raw.isna()] += f"missing {field}; "
        if kind == "amount":
            reason[val <= 0] += f"{field} is zero or negative (credit note?); "
        if kind in ("id", "account"):                     # Excel turned a long number into 8.74E+11: digits are lost
            reason[raw.str.fullmatch(r"\d(\.\d+)?[eE]\+\d+", na=False)] += f"{field} damaged by Excel; "
        out[field] = val
    ok = reason == ""
    return out[ok], df[~ok].assign(reject_reason=reason[~ok].str.rstrip("; "))


# ---------- what can this data support? ----------
def checks(tables):
    """For every fraud check: can it run on these tables, and if not, what is missing?"""
    inv = tables.get("invoices", pd.DataFrame())
    pay = tables.get("payments", pd.DataFrame())
    has = lambda t, *cols: all(c in tables.get(t, pd.DataFrame()) and tables[t][c].notna().any() for c in cols)
    base = has("invoices", "vendor_id", "amount", "invoice_date")
    paid_to = has("invoices", "destination_account") or has("payments", "destination_account")
    times = [t[c] for t, c in ((pay, "requested_at"), (inv, "requested_at"), (inv, "received_at")) if c in t]
    clock = any((t.dropna() != t.dropna().dt.normalize()).any() for t in times)
    rules = [
        ("duplicate invoice", base and has("invoices", "invoice_number"), "no invoice number"),
        ("invoice splitting", base, "needs vendor, amount and date"),
        ("PO mismatch", base and (has("invoices", "po_amount") or has("invoices", "po_id")
                                  and has("purchase_orders", "po_id", "approved_amount")), "no PO data"),
        ("bank account change", paid_to and has("vendor_bank_accounts", "account_number", "added_at"), "no bank account history"),
        ("trusted-channel check", paid_to and has("vendor_bank_accounts", "added_at") and has("vendor_contacts", "added_at"),
         "no contact or bank history"),
        ("unusual amount", base, "needs vendor, amount and date"),
        ("unusual frequency", base, "needs vendor, amount and date"),
        ("unusual time", clock, "no time of day in the request/received dates"),
    ]
    return pd.DataFrame([dict(check=n, can_run=bool(ok), reason="" if ok else why) for n, ok, why in rules])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python -m aegispay.mapping FILE.csv [table]")
    raw, name = read_csv(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "invoices"
    found = suggest(raw, name)
    print(found.to_string(index=False))
    for f in found[found.required & (found.status == "missing")].field:
        if f == "vendor_id" and (found[found.field == "vendor_name"].column.notna()).any():
            print("\nNo vendor ID column. The vendor name can be used instead, but two spellings would count as two vendors.")
        else:
            print(f"\nNo column name matches required field '{f}'. Possible columns: "
                  f"{candidates(raw, name, f, set(found[found.status == 'confident'].column))}")
