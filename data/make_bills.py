"""Make test bills: PDFs in four designs, and bad phone photos of them. Needs fpdf2 (requirements-dev.txt)."""
import io
import random

import pypdfium2 as pdfium
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

UNICODE = "/usr/share/fonts/truetype/dejavu/DejaVuSans"    # the built-in PDF fonts have no rupee sign


def inr(n):
    whole, cents = f"{n:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return (head + "," if head else "") + tail + "." + cents


def pdf(b, design=0):
    """b: vendor, invoice_number, po_id, item, quantity, unit_price, invoice_amount, invoice_date, due_date, account, ifsc"""
    f = FPDF(unit="pt", format="A4")
    f.add_page()
    font, cash = "Helvetica", "Rs. "
    if design in (1, 3):
        f.add_font("U", "", UNICODE + ".ttf")
        f.add_font("U", "B", UNICODE + "-Bold.ttf")
        font, cash = "U", "₹"

    def t(x, y, s, size=10, bold=False, right=False):
        f.set_font(font, "B" if bold else "", size)
        f.text(x - (f.get_string_width(s) if right else 0), y, s)
    dmy, words = "%d/%m/%Y", "%d %b %Y"
    line = lambda y: f.line(50, y, 545, y)  # noqa: E731
    if design == 0:                                        # classic: labels and values on one line
        t(50, 70, b["vendor"], 18, True); t(50, 88, "Industrial Area, Bengaluru 560058", 9); t(545, 70, "TAX INVOICE", 14, True, True)
        t(50, 130, "Bill to: Acme Manufacturing Pvt Ltd"); t(350, 130, f"Invoice No: {b['invoice_number']}"); t(350, 146, f"Invoice Date: {b['invoice_date']:{dmy}}")
        t(350, 162, f"Due Date: {b['due_date']:{dmy}}"); t(350, 178, f"PO No: {b['po_id']}")
        heads, y = ("Description", "Qty", "Unit Price", "Amount"), 230
        xs = (50, 330, 440, 545)
        bank = [f"Bank Account No: {b['account']}", f"IFSC Code: {b['ifsc']}"]
        total = "Grand Total"
    elif design == 1:                                      # modern: values under their labels
        t(50, 80, "Invoice", 26, True); t(545, 70, b["vendor"], 12, True, True); t(545, 86, "GSTIN 29ABCDE1234F1Z5", 9, False, True)
        for x, k, v in ((50, "Invoice number", b["invoice_number"]), (190, "Date of issue", f"{b['invoice_date']:{words}}"), (320, "Due date", f"{b['due_date']:{words}}"), (440, "Purchase order", b["po_id"])):
            t(x, 130, k, 9); t(x, 146, v, 11, True)
        heads, y, xs = ("Item", "Quantity", "Rate", "Total"), 210, (50, 330, 440, 545)
        bank = ["Pay to", f"Account number  {b['account']}", f"IFSC  {b['ifsc']}"]
        total = "Total due"
    elif design == 2:                                      # small shop: other words, dashes in dates
        t(297 - 60, 60, "BILL", 20, True); t(50, 95, "From: " + b["vendor"], 12, True)
        t(50, 120, "Bill No."); t(130, 120, b["invoice_number"]); t(300, 120, "Dated"); t(380, 120, f"{b['invoice_date']:%d-%m-%Y}")
        t(50, 138, "Order Ref"); t(130, 138, b["po_id"]); t(300, 138, "Pay by"); t(380, 138, f"{b['due_date']:%d-%m-%Y}")
        heads, y, xs = ("Particulars", "Qty", "Rate", "Amount"), 190, (50, 330, 440, 545)
        bank = [f"A/c No. {b['account']}   IFSC {b['ifsc']}"]
        total = "Total"
    else:                                                  # payment box on the right, tax lines
        t(50, 60, b["vendor"].upper(), 15, True); t(50, 76, "Tel +91-00000-00000", 9)
        t(50, 110, "INVOICE #" + b["invoice_number"], 13, True); t(50, 128, f"Issue date {b['invoice_date']:%d %B %Y}"); t(50, 144, f"Payment due {b['due_date']:%d %B %Y}"); t(50, 160, f"Your order no. {b['po_id']}")
        heads, y, xs = ("Description", "Units", "Unit price", "Line total"), 210, (50, 330, 440, 545)
        bank = ["Bank transfer details", f"A/C: {b['account']}", f"IFSC: {b['ifsc']}"]
        total = "Amount payable"
    line(y - 14)
    for i, (x, h) in enumerate(zip(xs, heads)):
        t(x, y, h, 10, True, i > 0)
    line(y + 6)
    row = (b["item"], str(b["quantity"]), cash + inr(b["unit_price"]), cash + inr(b["invoice_amount"]))
    for i, (x, v) in enumerate(zip(xs, row)):
        t(x, y + 24, v, 10, False, i > 0)
    line(y + 34)
    if design in (0, 3):
        t(440, y + 56, "Subtotal", 10, False, True); t(545, y + 56, cash + inr(b["invoice_amount"]), 10, False, True)
    t(440, y + 76, total, 11, True, True); t(545, y + 76, cash + inr(b["invoice_amount"]), 11, True, True)
    for i, s in enumerate(bank):
        t(50, y + 130 + 16 * i, s)
    t(50, 780, "Thank you for your business.", 9)
    return bytes(f.output())


def photo(data, seed=0, hard=1.0):
    """The bill as a phone would see it: tilted, uneven light, slightly out of focus, compressed."""
    r = random.Random(seed)
    page = pdfium.PdfDocument(data)[0].render(scale=2.2).to_pil().convert("RGB").crop((0, 0, 1309, 1200))
    im = Image.new("RGB", (page.width + 160, page.height + 160), (92, 78, 66))
    im.paste(page, (80, 80))
    im = im.rotate(r.uniform(-2.5, 2.5) * hard, Image.BICUBIC, fillcolor=(92, 78, 66))
    shade = Image.new("L", im.size)
    d, a = ImageDraw.Draw(shade), r.uniform(90, 130) * hard
    for x in range(im.width):
        d.line((x, 0, x, im.height), fill=int(a * x / im.width))
    im = Image.composite(Image.new("RGB", im.size, (30, 26, 22)), im, shade)
    im = ImageEnhance.Contrast(im).enhance(r.uniform(.75, .95)).filter(ImageFilter.GaussianBlur(r.uniform(.6, 1.3) * hard))
    noise = Image.effect_noise(im.size, 22 * hard).convert("RGB")
    im = Image.blend(im, noise, .07 * hard)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=r.randint(45, 70))
    return out.getvalue()


def samples(folder):
    """The demo bills. They match the open orders that backend.seed creates."""
    from datetime import date
    from pathlib import Path
    out = Path(folder)
    out.mkdir(exist_ok=True)
    day = dict(invoice_date=date(2026, 12, 26), due_date=date(2027, 1, 25))
    honest = day | dict(vendor="Coral Services 22", invoice_number="CS-2201", po_id="PO100003", item="Laptop", quantity=3, unit_price=15229.79, invoice_amount=45689.37,
                        account="720462046321", ifsc="TEST0746104")
    snap = day | dict(vendor="Delta Solutions 78", invoice_number="DS-0457", po_id="PO100013", item="Material batch", quantity=35, unit_price=886.75, invoice_amount=31036.25,
                      account="370577419860", ifsc="TEST0035175")
    costly = day | dict(vendor="Falcon Enterprises 36", invoice_number="FE-1180", po_id="PO100014", item="Freight load", quantity=52, unit_price=579.68, invoice_amount=30143.36,
                        account="508737490059", ifsc="TEST0063367")
    fake = day | dict(vendor="Indus Tech 28", invoice_number="IT-3302", po_id="PO100018", item="Material batch", quantity=33, unit_price=1890.59, invoice_amount=62389.47,
                      account="555000111222", ifsc="TEST0999999")
    (out / "1-honest.pdf").write_bytes(pdf(honest, 1))
    (out / "2-honest-photo.jpg").write_bytes(photo(pdf(snap, 0), 4))
    (out / "3-price-too-high.pdf").write_bytes(pdf(costly, 3))
    (out / "4-changed-bank-account.pdf").write_bytes(pdf(fake, 2))
    # a second set from other vendors, for when the first four are already used
    lotus = day | dict(vendor="Lotus Services 76", invoice_number="LS-0619", po_id="PO100005", item="Service visit", quantity=35, unit_price=2405.96, invoice_amount=84208.60,
                       account="930602756717", ifsc="TEST0586536")
    apex = day | dict(vendor="Apex Solutions 44", invoice_number="AS-7730", po_id="PO100016", item="Stationery kit", quantity=2, unit_price=13270.00, invoice_amount=26540.00,
                      account="744200602937", ifsc="TEST0343322")
    extra = day | dict(vendor="Maple Solutions 72", invoice_number="MS-2045", po_id="PO100006", item="Material batch", quantity=66, unit_price=212.71, invoice_amount=14038.86,
                       account="620452393983", ifsc="TEST0576807")
    fraud = day | dict(vendor="Delta Supplies 13", invoice_number="DE-5512", po_id="PO100017", item="Laptop", quantity=51, unit_price=846.43, invoice_amount=43167.93,
                       account="555000333444", ifsc="TEST0888888")
    (out / "5-honest.pdf").write_bytes(pdf(lotus, 0))
    (out / "6-honest-photo.jpg").write_bytes(photo(pdf(apex, 1), 4))
    (out / "7-too-many-items.pdf").write_bytes(pdf(extra, 2))
    (out / "8-fake-account-and-price.pdf").write_bytes(pdf(fraud, 3))


if __name__ == "__main__":
    from pathlib import Path
    samples(Path(__file__).parents[1] / "samples")
