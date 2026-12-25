from pathlib import Path

import pandas as pd
import pytest

from aegispay.mapping import MappingError, apply, candidates, checks, read_csv, suggest, to_amount, to_date

DATA = Path(__file__).parents[1] / "data"
S = lambda *v: pd.Series(v, dtype="string", name="col")

# The same invoices with the headers other systems use.
RENAMES = {
    "sap": dict(vendor_id="LIFNR", amount="WRBTR", invoice_date="BLDAT", invoice_number="XBLNR", po_id="EBELN", quantity="MENGE", received_at="BUDAT"),
    "oracle": dict(vendor_id="SUPPLIER_NUM", amount="INVOICE_AMOUNT", invoice_date="INVOICE_DATE", invoice_number="INVOICE_NUM", po_id="PO_NUMBER"),
    "short": dict(vendor_id="Vend Cd", amount="Bill_Amt", invoice_date="Bill Dt", invoice_number="BillNo", po_id="P.O. No", due_date="DueDt"),
    "camel": dict(vendor_id="supplierCode", amount="invoiceTotal", invoice_date="invoiceDate", invoice_number="invoiceRef", po_id="purchaseOrderNo", unit_price="unitPrice"),
    "typos": dict(vendor_id="Vender ID", amount="Invoice Ammount", invoice_date="Invoce Date", invoice_number="Invoice Numbr", po_id="PO Numer"),
}


@pytest.fixture(scope="module")
def invoices():
    return read_csv(DATA / "generated/invoices.csv")


@pytest.mark.parametrize("style", RENAMES)
def test_other_systems_headers(invoices, style):
    names = RENAMES[style]
    raw = invoices[list(names)].rename(columns=names).sample(frac=1, axis=1, random_state=1)
    got = suggest(raw, "invoices").set_index("field")
    assert got.column.dropna().to_dict() == names


def test_meaningless_headers_are_never_guessed(invoices):
    raw = invoices.set_axis([f"col{i}" for i in range(invoices.shape[1])], axis=1)
    assert (suggest(raw, "invoices").status == "missing").all()


def test_values_overrule_a_misleading_name(invoices):
    raw = invoices[["vendor_id", "amount", "invoice_date"]].rename(columns={"vendor_id": "Amount", "amount": "Vendor"})
    got = suggest(raw, "invoices").set_index("field")
    assert got.column["amount"] != "Amount"


def test_real_company_file():
    raw = read_csv(DATA / "real/bpi2019_sample.csv")
    got = suggest(raw, "invoices").set_index("field")
    assert got.column["vendor_id"] == "Vendor" and got.column["po_id"] == "Purchasing Document"
    assert "Cumulative net worth (EUR)" in candidates(raw, "invoices", "amount")
    good, bad = apply(raw, "invoices", dict(vendor_id="Vendor", amount="Cumulative net worth (EUR)",
                                           invoice_date="Invoice Recorded", po_id="Purchasing Document"))
    assert len(good) == len(raw) and bad.empty
    can = checks({"invoices": good}).set_index("check").can_run
    assert can["unusual amount"] and not can["duplicate invoice"] and not can["bank account change"] and not can["PO mismatch"]


def test_our_own_data_supports_every_check():
    from aegispay.mapping import FIELDS
    tables = {}
    for t in FIELDS:
        raw = read_csv(DATA / f"generated/{t}.csv")
        tables[t], bad = apply(raw, t, {f: f for f in FIELDS[t] if f in raw})
        assert bad.empty and len(tables[t]) == len(raw)
    assert checks(tables).can_run.all()


def test_amount_formats():
    assert to_amount(S("₹1,20,000.50", "Rs. 500", "(250.00)", "abc", "INR 75", "100-")).fillna(-1).tolist() == [120000.5, 500, -250, -1, 75, -100]
    assert to_amount(S("1.234,56", "€ 99,90")).tolist() == [1234.56, 99.9]


def test_dates():
    assert to_date(S("03/04/2025", "25/04/2025")).dt.month.tolist() == [4, 4]
    assert to_date(S("04/03/2025", "04/25/2025")).dt.month.tolist() == [4, 4]
    assert to_date(S("20250131"))[0] == to_date(S("2025-01-31"))[0] == to_date(S("31-Jan-2025"))[0]
    with pytest.raises(MappingError, match="could be"):
        to_date(S("03/04/2025"))
    assert to_date(S("03/04/2025"), day_first=False)[0].month == 3


def test_bad_rows_are_reported_not_dropped():
    raw = pd.DataFrame({"v": ["0012", None, "3", "4", "5"], "a": ["10", "10", "x", "-5", "7"],
                        "d": ["2025-01-01"] * 5, "acct": ["001", "2", "3", "4", "8.74E+11"]}, dtype="string")
    good, bad = apply(raw, "invoices", dict(vendor_id="v", amount="a", invoice_date="d", destination_account="acct"))
    assert good.vendor_id.tolist() == ["0012"]                       # leading zeros survive
    assert len(good) + len(bad) == len(raw)
    assert [r.split(" ")[0] for r in bad.reject_reason] == ["missing", "unreadable", "amount", "destination_account"]


@pytest.mark.parametrize("mapping, message", [
    (dict(vendor_id="v"), "Required"), (dict(vendor_id="zz", amount="a", invoice_date="d"), "not in the file"),
    (dict(vendor_id="v", amount="a", invoice_date="a"), "two fields"), (dict(nonsense="v"), "Unknown")])
def test_wrong_mappings_are_refused(mapping, message):
    with pytest.raises(MappingError, match=message):
        apply(pd.DataFrame({"v": ["1"], "a": ["1"], "d": ["2025-01-01"]}), "invoices", mapping)


def test_money_is_never_offered_as_a_bank_account():
    raw = pd.DataFrame({"Net Amount": ["1200.50", "88.10"], "Balance": ["10.00", "5.25"]}, dtype="string")
    got = suggest(raw, "invoices").set_index("field").column
    assert got[["destination_account", "destination_ifsc"]].isna().all()


def test_every_confident_match_is_right_on_unplanned_headers(invoices):
    names = {"DocNum": "invoice_number", "DocDate": "invoice_date", "DocTotal": "amount", "Entered On": "received_at",
             "Inv #": "invoice_number", "Bill Date": "invoice_date", "Gross Total": "amount", "Supplier": "vendor_id"}
    for cols in (["DocNum", "DocDate", "DocTotal", "Supplier"], ["Inv #", "Bill Date", "Gross Total", "Entered On"]):
        raw = invoices[[names[c] for c in cols]].set_axis(cols, axis=1)
        got = suggest(raw, "invoices")
        for r in got[got.status == "confident"].itertuples():
            assert names[r.column] == r.field
