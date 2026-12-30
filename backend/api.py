"""The REST API. Start it with:  uvicorn backend.api:app
The database address comes from backend/config.py."""
import json
import mimetypes
import re
import time
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Body, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from aegispay import mapping
from aegispay.features import build
from aegispay.models import MODEL_DIR, load_model
from aegispay.risk import assess_all

from . import service as s
from .config import database_url

state = {}


@asynccontextmanager
async def lifespan(app):
    state["model"] = state["version"] = None
    if (MODEL_DIR / "fraud_model.joblib").exists():
        state["model"], state["version"] = load_model(), json.loads((MODEL_DIR / "about.json").read_text())["version"]
    with ConnectionPool(database_url(), min_size=1, max_size=8) as pool:
        state["pool"] = pool
        yield


app = FastAPI(title="AegisPay", lifespan=lifespan)


@app.exception_handler(s.Refused)
def refused(_: Request, e: s.Refused):
    return JSONResponse({"detail": str(e)}, e.code)


@app.exception_handler(mapping.MappingError)
def bad_mapping(_: Request, e):
    return JSONResponse({"detail": str(e)}, 422)


@app.exception_handler(psycopg.errors.RaiseException)
def firewall(_: Request, e):
    return JSONResponse({"detail": e.diag.message_primary}, 409)


def cursor():
    """One transaction per request: it is saved only if the whole request succeeds."""
    with state["pool"].connection() as c, c.cursor() as cur:
        yield cur


Cur = Annotated[psycopg.Cursor, Depends(cursor, scope="function")]


def token(authorization: Annotated[str, Header()] = ""):
    return authorization.removeprefix("Bearer ").strip()


def current_user(cur: Cur, t: Annotated[str, Depends(token)]):
    return s.user_of(cur, t)


User = Annotated[dict, Depends(current_user)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]
Money = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]


class Login(BaseModel):
    username: Text
    password: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class NewPayment(BaseModel):
    vendor_id: Text
    invoice_number: Text
    po_id: Text | None = None
    quantity: Annotated[int, Field(gt=0, le=10**9)]
    unit_price: Money
    invoice_amount: Money
    payment_amount: Money
    invoice_date: date
    due_date: date
    destination_account: Text
    destination_ifsc: Text
    document_id: int | None = None                         # the uploaded bill, if there is one
    verified: bool = False                                 # the clerk compared the form with the bill

    @model_validator(mode="after")
    def dates(self):
        if self.due_date < self.invoice_date:
            raise ValueError("The due date is before the invoice date.")
        return self


def shaped(pattern, message, tidy=str.strip):
    """Text that must look right, with a message a person understands."""
    def check(x):
        x = tidy(x)
        if not re.fullmatch(pattern, x):
            raise ValueError(message)
        return x
    return Annotated[str, AfterValidator(check)]


class NewVendor(BaseModel):
    vendor_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=100)]
    category: Text
    account_number: shaped(r"[0-9]{9,18}", "A bank account number has 9 to 18 digits.", lambda x: re.sub(r"[\s-]", "", x))
    ifsc: shaped(r"[A-Z]{4}0[A-Z0-9]{6}", "An IFSC code has 4 letters, a zero, then 6 letters or digits.", lambda x: x.strip().upper())
    phone: shaped(r"\+?[0-9][0-9 -]{6,18}[0-9]", "Enter a phone number with 8 to 20 digits.")
    email: shaped(r"([^@\s]{1,64}@[^@\s]{1,180}\.[^@\s.]{2,20})?", "This does not look like an email address.") = ""
    identity_checked: bool = False
    bank_checked: bool = False


class NewOrder(BaseModel):
    po_id: Text
    item: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    quantity: Annotated[int, Field(gt=0, le=10**9)]
    unit_price: Money
    order_date: date

    @model_validator(mode="after")
    def dates(self):
        if self.order_date > date.today():
            raise ValueError("The order date is in the future.")
        return self


class Review(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    comments: Comment
    checks: list[str] = []
    contact_id: str | None = None


class WhatIf(BaseModel):
    checks: list[str] = []
    policy: dict[str, float] = {}
    contact_id: str | None = None


class Policy(BaseModel):
    changes: dict[str, float]
    reason: Comment


class Csv(BaseModel):
    text: Annotated[str, StringConstraints(min_length=1, max_length=25_000_000)]
    mapping: dict[str, str | None] = {}
    day_first: bool | None = None


# ---------- login ----------
failures = {}                                             # username -> (count, time of the last one)


@app.post("/api/login")
def login(cur: Cur, body: Login):
    n, last = failures.get(body.username, (0, 0))
    if n >= 5 and time.monotonic() - last < 60:
        raise s.Refused("Too many wrong attempts. Wait a minute and try again.", 429)
    try:
        t, user = s.login(cur, body.username, body.password)
    except s.Refused:
        if len(failures) > 10_000:
            failures.clear()
        failures[body.username] = (n + 1 if time.monotonic() - last < 60 else 1, time.monotonic())
        raise
    failures.pop(body.username, None)
    return {"token": t, "user": user}


@app.post("/api/logout")
def logout(cur: Cur, user: User, t: Annotated[str, Depends(token)]):
    s.logout(cur, t)


@app.get("/api/me")
def me(user: User):
    return user


# ---------- payments ----------
@app.get("/api/dashboard")
def dashboard(cur: Cur, user: User):
    return s.clean(s.dashboard(cur, user)) | {"model_version": state["version"]}


@app.get("/api/payments")
def payments(cur: Cur, user: User, status: Literal["", "MINE", "WAITING", "HELD", "BLOCKED", "RELEASED", "REJECTED", "PAID"] = "", search: Annotated[str, Query(max_length=64)] = "",
             page: Annotated[int, Query(ge=1, le=10**6)] = 1, size: Annotated[int, Query(ge=1, le=100)] = 25):
    return s.clean(s.listing(cur, status, search, page, size, user))


@app.post("/api/payments", status_code=201)
def submit(cur: Cur, user: User, body: NewPayment):
    pid = s.submit(cur, user, body.model_dump(), state["model"], state["version"])
    return s.clean(s.details(cur, pid))


@app.get("/api/payments/{payment_id}")
def payment(cur: Cur, user: User, payment_id: str):
    return s.clean(s.details(cur, payment_id))


@app.post("/api/payments/{payment_id}/review")
def review(cur: Cur, user: User, payment_id: str, body: Review):
    s.review(cur, user, payment_id, body.decision, body.comments, body.checks, body.contact_id)
    return s.clean(s.details(cur, payment_id))


@app.post("/api/payments/{payment_id}/what-if")
def what_if(cur: Cur, user: User, payment_id: str, body: WhatIf):
    return s.clean(s.what_if(cur, user, payment_id, state["model"], body.checks, body.policy, body.contact_id))


# ---------- bills and the demo bank ----------
@app.post("/api/bills", status_code=201)
def upload_bill(cur: Cur, user: User, data: Annotated[bytes, Body(media_type="application/octet-stream")], filename: Annotated[str, Query(min_length=1, max_length=200)]):
    """The file itself is the request body. Returns suggestions for the form; nothing is submitted."""
    return s.clean(s.read_bill(cur, user, data, filename))


@app.get("/api/bills/{document_id}/image")
def bill_image(cur: Cur, user: User, document_id: int):
    return Response(s.bill_image(cur, document_id), media_type="image/png", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@app.post("/api/payments/{payment_id}/pay")
def pay(cur: Cur, user: User, payment_id: str):
    done, why = s.pay(cur, user, payment_id)
    return JSONResponse({"detail": why}, 409) if why else s.clean(s.details(cur, payment_id))


@app.get("/api/bank")
def bank(cur: Cur, user: User, page: Annotated[int, Query(ge=1, le=10**6)] = 1):
    return s.clean(s.bank(cur, page))


# ---------- vendors ----------
@app.get("/api/reports")
def reports(cur: Cur, user: User):
    return s.clean(s.reports(cur))


@app.get("/api/directory")
def directory(cur: Cur, user: User, search: Annotated[str, Query(max_length=64)] = "", identity: Literal["", "yes", "no"] = "", page: Annotated[int, Query(ge=1, le=10**6)] = 1):
    return s.directory(cur, search, identity, page)


@app.get("/api/vendors")
def vendors(cur: Cur, user: User, search: Annotated[str, Query(max_length=64)] = ""):
    like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return s.rows(cur, """SELECT vendor_id, vendor_name, category, registered_at, kyc_verified,
                             (SELECT count(*) FROM payments p JOIN invoices i USING (invoice_id) WHERE i.vendor_id = v.vendor_id AND p.status IN ('HELD', 'BLOCKED')) AS waiting
                           FROM vendors v WHERE vendor_id ILIKE %s OR vendor_name ILIKE %s ORDER BY vendor_name, vendor_id LIMIT 30""", like, like)


@app.get("/api/vendors/{vendor_id}")
def vendor(cur: Cur, user: User, vendor_id: str):
    return s.clean(s.vendor(cur, vendor_id))


@app.post("/api/vendors", status_code=201)
def add_vendor(cur: Cur, user: User, body: NewVendor):
    return s.clean(s.vendor(cur, s.add_vendor(cur, user, body.model_dump())))


@app.post("/api/vendors/{vendor_id}/orders", status_code=201)
def add_order(cur: Cur, user: User, vendor_id: str, body: NewOrder):
    s.add_order(cur, user, vendor_id, body.model_dump())
    return s.clean(s.vendor(cur, vendor_id))


# ---------- policy ----------
@app.get("/api/policy")
def get_policy(cur: Cur, user: User):
    pid, settings = s.policy(cur)
    return {"policy_id": pid, "settings": settings}


@app.post("/api/policy")
def set_policy(cur: Cur, user: User, body: Policy):
    pid, settings = s.change_policy(cur, user, body.changes, body.reason)
    return {"policy_id": pid, "settings": settings}


@app.post("/api/policy/replay")
def replay(cur: Cur, user: User, changes: Annotated[dict[str, float], Body(embed=True)]):
    return s.clean(s.replay_policy(cur, state["model"], changes))


# ---------- audit ----------
@app.get("/api/audit")
def audit(cur: Cur, user: User, search: Annotated[str, Query(max_length=64)] = "", actor: Annotated[str, Query(max_length=64)] = "",
          event: Annotated[str, Query(max_length=64)] = "", page: Annotated[int, Query(ge=1, le=10**6)] = 1):
    return s.audit_entries(cur, search, actor, event, page)


@app.get("/api/audit/verify")
def verify(cur: Cur, user: User):
    return s.verify_audit(cur)


# ---------- another company's file ----------
def read(text):
    try:
        return mapping.read_text(text)
    except (ValueError, IndexError) as e:                 # pandas parser errors are ValueErrors
        raise s.Refused(f"This does not look like a CSV file: {e}", 422) from e


@app.post("/api/import/suggest")
def import_suggest(user: User, body: Csv):
    raw = read(body.text)
    return s.clean({"rows": len(raw), "columns": list(raw.columns), "suggestions": mapping.suggest(raw, "invoices").to_dict("records")})


@app.post("/api/import/assess")
def import_assess(cur: Cur, user: User, body: Csv):
    """Check a file with the rules. Nothing is saved. The ML models are not used: they learned from other data."""
    raw = read(body.text)
    good, bad = mapping.apply(raw, "invoices", body.mapping, body.day_first)
    if good.empty:
        raise s.Refused("No usable rows. First problem: " + (bad.reject_reason.iloc[0] if len(bad) else "the file is empty"), 422)
    _, settings = s.policy(cur)
    x = build({"invoices": good}, settings["approval_limit"])
    r = assess_all(x, None, settings)
    order = r.sort_values("score", ascending=False, kind="stable").head(200)
    vendor = dict(zip(good["invoice_id"] if "invoice_id" in good else [f"row{i}" for i in good.index], good.vendor_id))
    items = [{"id": i, "vendor_id": vendor[i], "amount": x.amount[i], "score": q.score, "decision": q.decision,
              "reasons": [f["reason"] for f in q.findings]} for i, q in zip(order.index, order.itertuples())]
    return s.clean({"accepted": len(good), "rejected": len(bad), "reject_reasons": bad.reject_reason.value_counts().head(10).to_dict() if len(bad) else {},
                    "decisions": r.decision.value_counts().to_dict(), "checks": mapping.checks({"invoices": good}).to_dict("records"), "items": items})


# ---------- the website ----------
SITE = Path(__file__).parents[1] / "frontend/dist"
mimetypes.add_type("text/javascript", ".js")            # some Windows computers say text/plain, and browsers then refuse to run it
mimetypes.add_type("text/css", ".css")
if SITE.exists():                                         # must stay last, it catches every other address
    app.mount("/", StaticFiles(directory=SITE, html=True))
