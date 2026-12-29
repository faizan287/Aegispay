"""Read an invoice from a PDF or a photo and suggest what to put in the form.

1. Get the text with its place on the page: straight from a digital PDF, or by OCR from a photo or scan.
2. Find each field next to, or below, its label ("Invoice No", "Due date", ...).
3. Cross-check: quantity x price should give the total, the order and the vendor should be on record.

Every value comes back as 'good', 'check' or 'missing'. These are suggestions. A person must compare them with the
bill, because one wrongly read digit can send the money to the wrong place.
"""
import io
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from itertools import product

from rapidfuzz import fuzz

MAX_SIDE = 2000                                            # pixels; enough to read, small enough to be quick
MAX_PIXELS = 60_000_000                                    # refuse picture "bombs" that would fill the memory
PAGES = 3
SURE = .9                                                  # OCR confidence below this means: please check


class UnreadableBill(ValueError):
    """The file is not a bill we can read."""


@dataclass
class Box:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    sure: float = 1.0

    @property
    def height(self):
        return self.y1 - self.y0

    def same_row(self, other):
        return min(self.y1, other.y1) - max(self.y0, other.y0) > .5 * min(self.height, other.height)


# ---------- 1. text ----------
_ocr, _lock = None, threading.Lock()


def ocr(image):
    global _ocr
    import logging
    import numpy as np
    with _lock:                                            # the engine is slow to load and is not safe to share
        if _ocr is None:
            from rapidocr import RapidOCR
            _ocr = RapidOCR()
            logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        r = _ocr(np.asarray(image)[:, :, ::-1])
    if r.txts is None:
        return []
    return [Box(t.strip(), float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max()), float(s))
            for t, b, s in zip(r.txts, r.boxes, r.scores) if t.strip()]


def read(data):
    """Returns (boxes, preview as PNG bytes, 'text' or 'ocr')."""
    if data[:5] == b"%PDF-":
        images, boxes, how = read_pdf(data)
    else:
        images, how = [open_image(data)], "ocr"
        boxes = ocr(images[0])
    if not boxes:
        raise UnreadableBill("No text was found. Try a sharper photo, taken straight from above.")
    out = io.BytesIO()
    images[0].save(out, "PNG", optimize=True)
    return boxes, out.getvalue(), how


def open_image(data):
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
        if im.width * im.height > MAX_PIXELS:
            raise UnreadableBill("This picture is too large.")
        im = ImageOps.exif_transpose(im).convert("RGB")    # phones store the turn separately
    except UnreadableBill:
        raise
    except Exception as e:                                 # a damaged picture can fail in many ways
        raise UnreadableBill("This is not a PDF, JPG, PNG or WebP file that can be opened.") from e
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    return im


def read_pdf(data):
    import pypdfium2 as pdfium
    with _lock:                                            # PDFium must not be used by two requests at once
        try:
            pdf = pdfium.PdfDocument(data)
            pages = [pdf[i] for i in range(min(len(pdf), PAGES))]
            images, boxes, top = [], [], 0
            for page in pages:
                w, h = page.get_size()
                images.append(page.render(scale=min(2, MAX_SIDE / max(w, h))).to_pil().convert("RGB"))
                tp = page.get_textpage()
                for i in range(tp.count_rects()):
                    x0, y0, x1, y1 = tp.get_rect(i)
                    text = " ".join(tp.get_text_bounded(x0, y0, x1, y1).split())
                    if text:
                        boxes.append(Box(text, x0, top + h - y1, x1, top + h - y0))
                top += h
        except pdfium.PdfiumError as e:
            raise UnreadableBill("This PDF is damaged or protected with a password.") from e
    if sum(len(b.text) for b in boxes) > 40:
        return images, boxes, "text"
    boxes, top = [], 0                                     # a scan inside a PDF: no text of its own
    for im in images:
        boxes += [Box(b.text, b.x0, b.y0 + top, b.x1, b.y1 + top, b.sure) for b in ocr(im)]
        top += im.height
    return images, boxes, "ocr"


# ---------- 2. fields ----------
MONEY = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d{1,2})?)(?:\s*/-)?"
DATE = r"(\d{1,2}[-/. ]\d{1,2}[-/. ]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?[- ]?[a-z]{3,9}\.?,?[- ]?\d{4}|[a-z]{3,9}\.? ?\d{1,2},? ?\d{4})"
LABELS = {                                                 # field: (labels, best first; what a value looks like)
    "invoice_number": ([r"(?:tax )?invoice ?(?:no|number|num|#|id)\b", r"bill ?(?:no|number|#)", r"inv\.? ?(?:no|#)"], r"([a-z0-9][a-z0-9/_.-]*\d[a-z0-9/_-]*)"),
    "po_id": ([r"purchase order ?(?:no|number|ref|#)?", r"p\.? ?o\.? ?(?:no|number|ref|#)", r"(?:your )?order ?(?:no|number|ref|#)", r"\bpo\b"], r"([a-z]{1,8}[-/]?\d[a-z0-9/-]*|\d[a-z0-9/-]{2,})"),
    "due_date": ([r"due (?:date|on|by)", r"payment due", r"pay(?:able)? by"], DATE),
    "invoice_date": ([r"(?:invoice|bill|issue) date", r"date of (?:issue|invoice)", r"dated?\b"], DATE),
    "invoice_amount": ([r"grand total", r"(?:invoice|bill) total", r"total (?:amount )?(?:due|payable)", r"(?:net )?amount (?:due|payable)", r"balance due", r"net payable",
                        r"total amount", r"(?<!sub)(?<!sub )(?<!sub-)\btotal\b"], MONEY),
    "destination_account": ([r"(?:bank )?a ?/ ?c ?(?:no|number|#)?", r"(?:bank )?account ?(?:no|number|#)", r"acc(?:t|ount)?\.? ?(?:no|#)?"], r"(\d(?:[ -]?\d){7,19})"),
    "destination_ifsc": ([r"ifsc(?: ?code)?", r"ifs code"], r"([a-z]{4} ?[0o] ?[a-z0-9]{6})"),
}
FIELDS = ("vendor_id", "invoice_number", "po_id", "quantity", "unit_price", "invoice_amount", "invoice_date", "due_date", "destination_account", "destination_ifsc")
END = r"[\s.:#\-–]*"


def find(boxes, field):
    """Best (raw value, OCR confidence) for one field."""
    labels, shape = LABELS[field]
    for label in labels:
        hits = []
        for b in boxes:
            m = re.search(label + r"\.?", b.text, re.I)
            if not m or (field == "invoice_date" and re.search("due|order|delivery", b.text[:m.start()] or "", re.I)):
                continue
            inside = re.match(END + shape, b.text[m.end():], re.I)
            if inside:
                hits.append((inside[1], b.sure, b))
                continue
            if b.text[m.end():].strip(" .:#-–"):           # other words follow: this is a sentence, not a label
                if not re.fullmatch(r"[\s.:#(\-–]*(?:inr|rs\.?|₹|incl\.?.*|in .*)?\)?[\s:]*", b.text[m.end():], re.I):
                    continue
            right = sorted((o for o in boxes if o is not b and o.same_row(b) and o.x0 >= b.x0 + .5 * (b.x1 - b.x0)), key=lambda o: o.x0)
            below = sorted((o for o in boxes if o.y0 >= b.y0 + .5 * b.height and o.y0 - b.y1 < 2.5 * b.height and min(o.x1, b.x1) > max(o.x0, b.x0)
                            and not o.same_row(b)), key=lambda o: o.y0)
            for o in right[:2] + below[:1]:
                v = re.match(END + shape + r"\W*$", o.text, re.I)
                if v:
                    hits.append((v[1], min(b.sure, o.sure), o))
                    break
        if hits:
            value, sure, _ = hits[-1] if field == "invoice_amount" else hits[0]      # totals come last on a bill
            return value.strip(), sure
    return None, 0


def number(text):
    try:
        return float(re.sub(r"[^\d.]", "", text.replace("O", "0")))
    except ValueError:
        return None


def items(boxes):
    """Rows of the item table as (quantity, unit price, confidence)."""
    heads = lambda pattern: [b for b in boxes if re.fullmatch(pattern, b.text.strip(" .:"), re.I)]  # noqa: E731
    for q, p in product(heads(r"qty|quantity|nos|units"), heads(r"(?:unit )?(?:price|rate|cost)(?: ?/ ?unit)?(?: ?\(?(?:rs\.?|inr|₹)\)?)?|unit price.*")):
        if not q.same_row(p):
            continue
        near = lambda b, head: abs((b.x0 + b.x1) / 2 - (head.x0 + head.x1) / 2) < max(head.x1 - head.x0, b.x1 - b.x0) * .9 + head.height  # noqa: E731
        found, last = [], q.y1
        for b in sorted((b for b in boxes if b.y0 > q.y0 + .5 * q.height and near(b, q)), key=lambda b: b.y0):
            if b.y0 - last > 5 * q.height or not re.fullmatch(r"\d[\d,]*(?:\.0+)?(?: ?(?:nos|pcs|units?|kg|hrs?|days?))?\.?", b.text, re.I):
                break
            price = [o for o in boxes if o.same_row(b) and near(o, p) and re.fullmatch(MONEY, o.text, re.I)]
            if not price:
                break
            found.append((number(re.match(r"[\d,.]+", b.text)[0]), number(price[0].text.lower().replace("rs.", "")), min(b.sure, price[0].sure)))
            last = b.y1
        if found:
            return found
    return []


def as_date(text):
    """(date, certain). Bills in India write the day first; 03/04/2025 could still be read both ways."""
    t = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text, flags=re.I)
    t = " ".join(re.sub(r"[-/.,]", " ", t).split())
    t = re.sub(r"(?<=\d)(?=[A-Za-z])|(?<=[A-Za-z])(?=\d)", " ", t)
    for form in ("%d %m %Y", "%Y %m %d", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
        try:
            d = datetime.strptime(t, form).date()
        except ValueError:
            continue
        return (d, form != "%d %m %Y" or d.day > 12 or d.day == d.month) if 2000 <= d.year <= 2100 else (None, False)
    return None, False


def match_vendor(boxes, vendors):
    """vendors: [(id, name)]. An exact name is sure. A near one is offered only if its numbers agree."""
    plain = lambda s: " ".join(re.findall(r"[a-z]+|\d+", s.lower()))  # noqa: E731
    lines = [(plain(b.text), b.sure) for b in sorted(boxes, key=lambda b: b.y0)]
    names = [(vid, name, plain(name)) for vid, name in vendors]
    exact = [(vid, name, sure) for text, sure in lines for vid, name, n in names if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)]
    if exact:
        same = {vid for vid, name, _ in exact if name == exact[0][1]}
        return exact[0][0], "good" if len(same) == 1 and exact[0][2] >= SURE else "check"
    best = max(((fuzz.ratio(text, n), vid) for text, _ in lines for vid, _, n in names if re.findall(r"\d+", text) == re.findall(r"\d+", n)), default=(0, None))
    return (best[1], "check") if best[0] >= 85 else (None, "missing")


def suggest(boxes, vendors=()):
    """{field: {value, status, note}} for the form."""
    out = {f: {"value": None, "status": "missing", "note": "Not found on the bill"} for f in FIELDS}

    def put(field, value, good, note=""):
        out[field] = {"value": value, "status": "good" if good else "check", "note": note or ("" if good else "Hard to read")}

    vid, status = match_vendor(boxes, vendors)
    if vid:
        put("vendor_id", vid, status == "good", "" if status == "good" else "The name is close to this vendor, but not certain")
    else:
        out["vendor_id"]["note"] = "No vendor on record matches this bill"
    for f in ("invoice_number", "po_id"):
        v, sure = find(boxes, f)
        if v:
            put(f, v.upper().rstrip(".-/"), sure >= SURE)
    for f in ("invoice_date", "due_date"):
        v, sure = find(boxes, f)
        d, certain = as_date(v) if v else (None, False)
        if d:
            put(f, d.isoformat(), certain and sure >= SURE, "" if certain else "Read as day first, then month")
    if out["invoice_date"]["value"] and out["due_date"]["value"] and out["due_date"]["value"] < out["invoice_date"]["value"]:
        for f in ("invoice_date", "due_date"):
            put(f, out[f]["value"], False, "The due date is before the invoice date")
    v, sure = find(boxes, "destination_account")
    if v:
        put("destination_account", re.sub(r"\D", "", v), sure >= SURE)
    v, sure = find(boxes, "destination_ifsc")
    if v:
        v = v.replace(" ", "").upper()
        put("destination_ifsc", v[:4] + "0" + v[5:], sure >= SURE)      # the fifth character is always a zero
    amounts(boxes, put)
    return out


def amounts(boxes, put):
    raw, sure = find(boxes, "invoice_amount")
    total, rows = number(raw) if raw else None, items(boxes)
    if len(rows) > 1:
        note = f"The bill has {len(rows)} items. Enter 1 and the total, or check them one by one"
        put("quantity", None, False, note)
        put("unit_price", None, False, note)
    if len(rows) == 1:
        qty, price, s = rows[0]
        agree = lambda t, p: t and abs(qty * p - t) < .01 * qty + .01  # noqa: E731
        if total and not agree(total, price):
            # A rupee sign is often read as an extra first digit. Dropping it must make the sum right to be believed.
            fits = [(t, p) for t, p in product((total, chop(total)), (price, chop(price))) if agree(t, p)]
            if fits:
                total, price = fits[0]
                put("quantity", int(qty), s >= SURE)
                put("unit_price", price, False, "The first character was unclear")
                put("invoice_amount", total, False, "The first character was unclear")
                return
        ok = bool(agree(total, price))
        why = "" if ok else "Quantity times unit price does not give the total (tax may explain it)" if total else "No total found to compare with"
        put("quantity", int(qty) if qty == int(qty) else None, ok and s >= SURE, why)
        put("unit_price", price, ok and s >= SURE, why)
        if total:
            put("invoice_amount", total, ok and sure >= SURE, why)
    elif total:
        put("invoice_amount", total, False, "Could not be compared with the items")


def chop(n):
    s = f"{n:.2f}"[1:]
    return float(s) if s[0] not in "0." else 0.0
