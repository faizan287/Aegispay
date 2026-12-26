from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from aegispay.features import MEANING, build, load, plain_number
from aegispay.mapping import apply, read_csv

DATA = Path(__file__).parents[1] / "data"


@pytest.fixture(scope="module")
def tables():
    """Every 6th vendor plus their records: enough variety, but quick."""
    t = load(DATA / "generated")
    keep = set(t["vendors"].vendor_id.iloc[::6])
    out = {n: x[x.vendor_id.isin(keep)] for n, x in t.items() if "vendor_id" in x}
    out["payments"] = t["payments"][t["payments"].invoice_id.isin(out["invoices"].invoice_id)]
    return out


@pytest.fixture(scope="module")
def facts(tables):
    return build(tables)


def as_of(tables, now):
    """The tables exactly as they looked at one moment."""
    past = dict(tables)
    for n, col in (("payments", "requested_at"), ("invoices", "received_at"), ("purchase_orders", "order_date"),
                   ("vendor_bank_accounts", "added_at"), ("vendor_contacts", "added_at")):
        past[n] = tables[n][tables[n][col] <= now].copy()
    for n in ("vendor_bank_accounts", "vendor_contacts"):
        past[n].loc[past[n].verified_at > now, "verified_at"] = pd.NaT       # not verified YET
    return past


@pytest.mark.parametrize("day", ["2025-04-01", "2025-07-15", "2025-11-01"])
def test_no_payment_sees_its_future(tables, facts, day):
    """Go back to a given day. Facts of earlier payments must not change at all."""
    then = build(as_of(tables, pd.Timestamp(day)))
    assert len(then) > 300
    pd.testing.assert_frame_equal(then, facts.loc[then.index])


def test_no_payment_sees_its_future_at_the_risky_moments():
    """Go back to the exact second of single payments, mostly ones requested just before something
    about the vendor changed or was verified. That is where a leak would hide."""
    t = load(DATA / "generated")
    p = t["payments"].merge(t["invoices"][["invoice_id", "vendor_id"]], on="invoice_id")
    risky = []
    for n in ("vendor_bank_accounts", "vendor_contacts"):
        x = p.merge(t[n][["vendor_id", "added_at", "verified_at"]], on="vendor_id")
        pending = (x.added_at <= x.requested_at) & (x.verified_at > x.requested_at)
        soon = (x.added_at > x.requested_at) & (x.added_at < x.requested_at + pd.Timedelta(days=3))
        risky += [x[pending].drop_duplicates("payment_id").head(25), x[soon].drop_duplicates("payment_id").head(25)]
        assert pending.sum() >= 10 and soon.sum() >= 10
    for r in pd.concat(risky + [p.sample(25, random_state=0)]).drop_duplicates("payment_id").itertuples():
        mine = {n: x[x.vendor_id == r.vendor_id] for n, x in t.items() if "vendor_id" in x}
        mine["payments"] = t["payments"][t["payments"].invoice_id.isin(mine["invoices"].invoice_id)]
        pd.testing.assert_frame_equal(build(as_of(mine, r.requested_at)).loc[[r.payment_id]], build(mine).loc[[r.payment_id]])


def test_one_vendor_alone_gives_the_same_facts(tables, facts):
    v = tables["vendors"].vendor_id.iloc[3]
    one = build(tables, vendors=[v])
    pd.testing.assert_frame_equal(one, facts.loc[one.index])


def world(**extra):
    """One vendor, five normal invoices of 30,000, ten days apart, then the invoice under test."""
    when = pd.date_range("2025-01-06 10:00", periods=5, freq="10D")
    inv = pd.DataFrame({"invoice_id": list("abcde"), "invoice_number": [f"INV-00{n}" for n in range(101, 106)], "vendor_id": "V",
                        "po_id": None, "quantity": 1.0, "unit_price": 30000.0, "amount": 30000.0, "invoice_date": when.normalize(),
                        "received_at": when, "requested_at": when + pd.Timedelta(hours=1), "destination_account": "OLD"})
    new = dict(inv.iloc[-1], invoice_id="x", invoice_number="INV-00999", invoice_date=pd.Timestamp("2025-03-10"),
               received_at=pd.Timestamp("2025-03-10 10:00"), requested_at=pd.Timestamp("2025-03-10 12:00")) | extra
    return {"invoices": pd.concat([inv, pd.DataFrame([new])], ignore_index=True)}


def test_unusual_amount():
    assert build(world(amount=300000.0)).loc["x", "amount_vs_recent"] == 10


def test_duplicate_numbers():
    assert build(world(invoice_number="INV-00103")).loc["x", "dup_exact"] == 1
    assert build(world(invoice_number="inv 103")).loc["x", ["dup_exact", "dup_similar"]].tolist() == [0, 1]
    assert build(world()).loc["x", ["dup_exact", "dup_similar", "dup_same_bill"]].tolist() == [0, 0, 0]
    assert plain_number("INV-00813") == plain_number("INV-0O813") == plain_number("inv813A") != plain_number("INV-00814")


def test_po_mismatch_and_wrong_vendor():
    t = world(po_id="P1", quantity=120.0, unit_price=400.0, amount=48000.0)
    t["purchase_orders"] = pd.DataFrame([dict(po_id="P1", vendor_id="V", quantity=100.0, unit_price=400.0, approved_amount=40000.0)])
    x = build(t).loc["x"]
    assert np.isclose(x[["po_over_pct", "quantity_over_pct", "price_over_pct"]].astype(float), [20, 20, 0]).all() and x.po_wrong_vendor == 0
    t["purchase_orders"]["vendor_id"] = "SOMEONE ELSE"
    assert build(t).loc["x", "po_wrong_vendor"] == 1


def test_split_uses_the_approval_limit_it_is_given():
    t = world(amount=60000.0)
    second = t["invoices"].iloc[[-1]].assign(invoice_id="y", invoice_number="INV-1000", received_at=pd.Timestamp("2025-03-11 10:00"),
                                            requested_at=pd.Timestamp("2025-03-11 12:00"))
    t["invoices"] = pd.concat([t["invoices"], second], ignore_index=True)
    assert build(t).loc["y", "split_suspect"] == 1 and build(t).loc["x", "split_suspect"] == 0   # y had not arrived yet
    assert build(t, approval_limit=200_000).loc["y", "split_suspect"] == 0


def test_bank_takeover_and_trusted_channel():
    t = world(destination_account="NEW")
    ts = pd.Timestamp
    t["vendor_bank_accounts"] = pd.DataFrame({"vendor_id": "V", "account_number": ["OLD", "NEW"],
        "added_at": [ts("2023-01-01"), ts("2025-03-08")], "verified_at": [ts("2023-01-02"), pd.NaT]})
    t["vendor_contacts"] = pd.DataFrame({"vendor_id": "V", "channel": ["PHONE", "EMAIL", "EMAIL"], "value": list("pqr"),
        "added_at": [ts("2023-01-01"), ts("2023-01-01"), ts("2025-03-07")], "verified_at": [ts("2023-01-02"), ts("2023-01-02"), pd.NaT]})
    x = build(t).loc["x"]
    assert x[["bank_changed", "bank_unverified", "bank_first_use", "contact_changed_near_bank"]].tolist() == [1, 1, 1, 1]
    assert x.trusted_channels == 1                       # only the old phone; the new email does not count
    t["vendor_bank_accounts"] = t["vendor_bank_accounts"].iloc[:1]
    assert build(t).loc["x", "bank_unknown"] == 1


def test_missing_data_is_blank_not_safe():
    raw = read_csv(DATA / "real/bpi2019_sample.csv")
    raw = raw[raw.Vendor.isin(raw.Vendor.drop_duplicates().iloc[:60])]
    good, _ = apply(raw, "invoices", dict(vendor_id="Vendor", amount="Cumulative net worth (EUR)",
                                          invoice_date="Invoice Recorded", po_id="Purchasing Document"))
    x = build({"invoices": good})
    assert len(x) == len(good) and list(x) == list(MEANING)
    unknown = ["dup_exact", "bank_unverified", "bank_changed", "trusted_channels", "po_over_pct", "vendor_age_days"]
    assert x[unknown].isna().all().all() and x.amount.notna().all() and x.amount_vs_recent.notna().any()


def test_a_payment_is_not_part_of_its_own_history():
    t = world(amount=100.0)
    t["invoices"].loc[:4, "amount"] = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert build(t).loc["x", "amount_vs_recent"] == pytest.approx(100 / 30)


def test_account_registered_after_the_request_is_unknown():
    t = world(destination_account="NEW")
    t["vendor_bank_accounts"] = pd.DataFrame({"vendor_id": "V", "account_number": ["OLD", "NEW"],
        "added_at": pd.to_datetime(["2023-01-01", "2025-03-11"]), "verified_at": pd.to_datetime(["2023-01-02", "2025-03-11"])})
    assert build(t).loc["x", "bank_unknown"] == 1


def test_contact_verified_after_the_request_is_not_trusted():
    t = world()
    t["vendor_bank_accounts"] = pd.DataFrame({"vendor_id": ["V"], "account_number": ["OLD"], "added_at": pd.to_datetime(["2023-01-01"])})
    t["vendor_contacts"] = pd.DataFrame({"vendor_id": ["V"], "channel": ["PHONE"], "value": ["p"],
        "added_at": pd.to_datetime(["2023-01-01"]), "verified_at": pd.to_datetime(["2025-03-20"])})
    assert build(t).loc["x", "trusted_channels"] == 0


def orders(**second):
    """Two bills of 60,000 two days apart, on POs P1 and P2 unless changed."""
    ts = pd.Timestamp
    base = dict(vendor_id="V", quantity=1.0, unit_price=60000.0, amount=60000.0, invoice_date=ts("2025-03-10"), destination_account="OLD")
    a = base | dict(invoice_id="a", invoice_number="N-101", po_id="P1", received_at=ts("2025-03-10 10:00"), requested_at=ts("2025-03-10 12:00"))
    b = base | dict(invoice_id="b", invoice_number="N-102", po_id="P2", received_at=ts("2025-03-12 10:00"), requested_at=ts("2025-03-12 12:00")) | second
    pos = pd.DataFrame([dict(po_id=p, vendor_id="V", quantity=n, unit_price=60000.0, approved_amount=n * 60000.0) for p, n in (("P1", 1.0), ("P2", 1.0), ("P3", 2.0))])
    if second.get("po_id") == "P3":
        a["po_id"] = "P3"
    return build({"invoices": pd.DataFrame([a, b]), "purchase_orders": pos}).loc["b", ["dup_same_bill", "split_suspect"]].tolist()


def test_separate_orders_are_neither_duplicates_nor_splits():
    assert orders() == [0, 0]


def test_same_bill_and_split_when_no_separate_order_explains_it():
    assert orders(po_id="P1") == [1, 1]          # P1 is now billed twice
    assert orders(po_id="P3") == [0, 1]          # equal parts of one order: not a duplicate, but may be a split
    assert orders(po_id=None) == [1, 0]          # same amount and date, no order at all
