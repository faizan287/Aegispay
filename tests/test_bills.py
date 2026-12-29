import io
from datetime import date

import pandas as pd
import pytest

from aegispay.bills import Box, UnreadableBill, as_date, match_vendor, open_image, read, suggest

pytest.importorskip("fpdf")
from data.make_bills import pdf, photo  # noqa: E402

VENDORS = [("V1", "Delta Systems 80"), ("V2", "Delta Systems 60"), ("V3", "Apex Enterprises 70")]
BILL = dict(vendor="Delta Systems 80", invoice_number="INV-00813", po_id="PO19224", item="Laptop", quantity=59, unit_price=609.65, invoice_amount=35969.35,
            invoice_date=pd.Timestamp("2025-12-03"), due_date=pd.Timestamp("2026-01-22"), account="222912467420", ifsc="TEST0282775")
WANT = dict(vendor_id="V1", invoice_number="INV-00813", po_id="PO19224", quantity=59, unit_price=609.65, invoice_amount=35969.35, invoice_date="2025-12-03",
            due_date="2026-01-22", destination_account="222912467420", destination_ifsc="TEST0282775")


def values(data):
    return {k: f["value"] for k, f in suggest(read(data)[0], VENDORS).items()}


@pytest.mark.parametrize("design", range(4))
def test_digital_pdf(design):
    assert values(pdf(BILL, design)) == WANT


def test_photo():
    boxes, preview, how = read(photo(pdf(BILL, 0), 3))
    assert how == "ocr" and preview[:4] == b"\x89PNG"
    assert {k: f["value"] for k, f in suggest(boxes, VENDORS).items()} == WANT


def test_total_that_does_not_add_up_is_never_marked_good():
    got = suggest(read(pdf(BILL | dict(invoice_amount=85969.35)))[0], VENDORS)
    assert {got[f]["status"] for f in ("quantity", "unit_price", "invoice_amount")} == {"check"}


def test_rupee_sign_read_as_a_digit():
    def row(y, *cells):
        return [Box(t, x, y, x + 60, y + 10) for x, t in cells]
    boxes = row(0, (0, "Item"), (200, "Qty"), (300, "Rate")) + row(20, (0, "Laptop"), (200, "10"), (300, "71,000.00")) + row(60, (200, "Total"), (300, "710,000.00"))
    got = suggest(boxes)
    assert (got["unit_price"]["value"], got["invoice_amount"]["value"], got["invoice_amount"]["status"]) == (71000, 710000, "good")
    boxes[-1].text = "7710,000.00"
    got = suggest(boxes)
    assert (got["invoice_amount"]["value"], got["invoice_amount"]["status"]) == (710000, "check")


def test_similar_vendor_names_are_not_mixed_up():
    line = lambda t: [Box(t, 0, 0, 10, 10)]  # noqa: E731
    assert match_vendor(line("Delta Systems 60"), VENDORS) == ("V2", "good")
    assert match_vendor(line("Delta Svstems 60"), VENDORS) == ("V2", "check")
    assert match_vendor(line("Delta Systems 61"), VENDORS) == (None, "missing")
    assert match_vendor(line("Delta Systems 60"), VENDORS + [("V9", "Delta Systems 60")])[1] == "check"


@pytest.mark.parametrize("text, day, certain", [("03/04/2025", date(2025, 4, 3), False), ("22-12-2025", date(2025, 12, 22), True), ("3rd April 2025", date(2025, 4, 3), True),
                                               ("2025-04-03", date(2025, 4, 3), True), ("Apr 3, 2025", date(2025, 4, 3), True), ("31/02/2025", None, False)])
def test_dates(text, day, certain):
    assert as_date(text) == (day, certain)


def test_unreadable_files():
    from PIL import Image
    for data in (b"hello", b"%PDF-1.7 nonsense", b""):
        with pytest.raises(UnreadableBill):
            read(data)
    big = io.BytesIO()
    Image.new("1", (9000, 9000)).save(big, "PNG")
    with pytest.raises(UnreadableBill, match="too large"):
        open_image(big.getvalue())


@pytest.mark.parametrize("po", ["PO-77", "PO100003", "4500012345", "PO/26/118"])
def test_order_numbers_of_other_companies(po):
    assert values(pdf(BILL | dict(po_id=po), 1))["po_id"] == po
