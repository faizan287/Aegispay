"""What the backend does, without any web code. Every function takes an open cursor; the caller owns the
transaction, so a decision, its status and its audit entry are saved together or not at all."""
import hashlib
import math
import secrets
from datetime import datetime

import pandas as pd
from psycopg.types.json import Jsonb

from aegispay import bills, channels, replay, whatif
from aegispay.explain import explain
from aegispay.features import MEANING, build
from aegispay.risk import POLICY, assess

STATUS = {"APPROVE": "RELEASED", "HOLD": "HELD", "BLOCK": "BLOCKED"}


class Refused(Exception):
    """The request is understood but not allowed. code is the HTTP status."""
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


# ---------- small helpers ----------
def rows(cur, sql, *args):
    cur.execute(sql, args)
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def one(cur, sql, *args):
    found = rows(cur, sql, *args)
    return found[0] if found else None


def clean(x):
    """JSON has no NaN: unknown becomes null."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x.item() if hasattr(x, "item") else x


def facts_from_json(j):
    return {k: math.nan if j.get(k) is None else float(j[k]) for k in MEANING}


def audit(cur, event, actor, details, payment_id=None):
    cur.execute("INSERT INTO audit_log (payment_id, event, actor, details) VALUES (%s, %s, %s, %s)",
                (payment_id, event, actor, Jsonb(clean(details))))


# ---------- users ----------
def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def password_ok(password, stored):
    return secrets.compare_digest(hash_password(password, bytes.fromhex(stored.split(":")[0])), stored)


NOBODY = hash_password(secrets.token_hex(8))               # so an unknown name takes as long as a wrong password


def login(cur, username, password):
    u = one(cur, "SELECT * FROM users WHERE username = %s", username)
    if not password_ok(password, u["password_hash"] if u else NOBODY) or not u:
        raise Refused("Wrong username or password.", 401)
    token = secrets.token_urlsafe(32)
    cur.execute("DELETE FROM sessions WHERE expires_at < now()")
    cur.execute("INSERT INTO sessions VALUES (%s, %s, now() + interval '8 hours')", (hashlib.sha256(token.encode()).hexdigest(), u["user_id"]))
    return token, {k: u[k] for k in ("user_id", "username", "role")}


def user_of(cur, token):
    u = one(cur, "SELECT u.user_id, u.username, u.role FROM sessions s JOIN users u USING (user_id) WHERE token_hash = %s AND expires_at > now()",
            hashlib.sha256(token.encode()).hexdigest())
    if not u:
        raise Refused("Please log in.", 401)
    return u


def logout(cur, token):
    cur.execute("DELETE FROM sessions WHERE token_hash = %s", (hashlib.sha256(token.encode()).hexdigest(),))


# ---------- policy ----------
def policy(cur):
    p = one(cur, "SELECT * FROM policies ORDER BY policy_id DESC LIMIT 1")
    return p["policy_id"], POLICY | p["settings"]


def check_policy(change):
    if unknown := set(change) - set(POLICY):
        raise Refused(f"Unknown policy settings: {', '.join(sorted(unknown))}", 422)
    new = POLICY | change
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in change.values()):
        raise Refused("Policy settings must be positive numbers.", 422)
    if not new["hold_from"] < new["block_above"] < 100:
        raise Refused("HOLD must start below BLOCK, and BLOCK below 100.", 422)
    if new["fraud_hold"] > 1 or new["unusual_hold"] > 100:
        raise Refused("fraud_hold is a share up to 1 and unusual_hold a percentage up to 100.", 422)


def change_policy(cur, user, change, reason):
    if user["role"] != "MANAGER":
        raise Refused("Only the manager can change the policy.", 403)
    _, old = policy(cur)
    new = old | change
    check_policy(new)
    changed = {k: [old[k], new[k]] for k in new if old[k] != new[k]}
    if not changed:
        raise Refused("Nothing would change.", 422)
    pid = one(cur, "INSERT INTO policies (settings, created_by) VALUES (%s, %s) RETURNING policy_id", Jsonb(new), user["user_id"])["policy_id"]
    audit(cur, "POLICY_CHANGED", user["username"], {"policy_id": pid, "changed": changed, "reason": reason})
    return pid, new


# ---------- assessing ----------
KINDS = {"amount": float, "quantity": float, "unit_price": float, "approved_amount": float}


def frame(cur, sql, *args):
    cur.execute(sql, args)
    df = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
    for c in df:
        if c in KINDS:
            df[c] = df[c].astype(float)
        elif c.endswith(("_at", "_date")):
            df[c] = pd.to_datetime(df[c]).astype("datetime64[us]")
    return df


def vendor_tables(cur, vendor_id):
    """Everything known about one vendor, in the shape features.build() expects."""
    t = {
        "vendors": frame(cur, "SELECT * FROM vendors WHERE vendor_id = %s", vendor_id),
        "invoices": frame(cur, "SELECT * FROM invoices WHERE vendor_id = %s ORDER BY received_at, invoice_id", vendor_id),
        "payments": frame(cur, """SELECT p.payment_id, p.invoice_id, p.amount, p.destination_account, p.destination_ifsc, p.requested_at, p.status
                                  FROM payments p JOIN invoices i USING (invoice_id) WHERE i.vendor_id = %s""", vendor_id),
        "purchase_orders": frame(cur, """SELECT * FROM purchase_orders WHERE vendor_id = %s
                                         OR po_id IN (SELECT po_id FROM invoices WHERE vendor_id = %s)""", vendor_id, vendor_id),
        "vendor_bank_accounts": frame(cur, """SELECT * FROM vendor_bank_accounts WHERE vendor_id = %s OR account_number IN
                                         (SELECT destination_account FROM payments JOIN invoices USING (invoice_id) WHERE vendor_id = %s)""", vendor_id, vendor_id),
        "vendor_contacts": frame(cur, "SELECT * FROM vendor_contacts WHERE vendor_id = %s", vendor_id),
    }
    return t


def assess_payment(cur, payment_id, model, version, actor):
    """Score a payment, save the result, set its status and write the audit entry."""
    vendor = one(cur, "SELECT vendor_id FROM payments JOIN invoices USING (invoice_id) WHERE payment_id = %s", payment_id)["vendor_id"]
    policy_id, settings = policy(cur)
    row = build(vendor_tables(cur, vendor), settings["approval_limit"], [vendor]).loc[[payment_id]]
    prob = odd = None
    if model:
        prob, odd = float(model.probability(row)[0]), float(model.anomaly(row)[0])
    a = assess(row.iloc[0].to_dict(), prob, odd, settings)
    save(cur, payment_id, policy_id, version if model else None, row, a, prob, odd, explain(row, model, a, probability=prob, anomaly=odd), actor)
    return a


def save(cur, payment_id, policy_id, version, row, a, prob, odd, why, actor):
    aid = one(cur, """INSERT INTO risk_assessments (payment_id, policy_id, model_version, risk_score, decision, rule_points, fraud_points,
                unusual_points, fraud_probability, anomaly_score, low_confidence, facts, explanation)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING assessment_id""",
              payment_id, policy_id, version, a.score, a.decision, a.rule_points, a.fraud_points, a.unusual_points, prob, odd,
              a.low_confidence, Jsonb(clean(row.iloc[0].to_dict())), Jsonb(clean(why)))["assessment_id"]
    cur.executemany("INSERT INTO risk_factors (assessment_id, rule, points, minimum_decision, reason) VALUES (%s,%s,%s,%s,%s)",
                    [(aid, f.rule, f.points, f.minimum, f.reason) for f in a.findings])
    cur.execute("UPDATE payments SET status = %s WHERE payment_id = %s", (STATUS[a.decision], payment_id))
    audit(cur, "ASSESSED", actor, {"score": a.score, "decision": a.decision, "reasons": [f.reason for f in a.findings],
                                   "policy_id": policy_id, "model_version": version}, payment_id)


# ---------- vendors ----------
def vendor(cur, vendor_id):
    v = one(cur, "SELECT * FROM vendors WHERE vendor_id = %s", vendor_id)
    if not v:
        raise Refused("Vendor not found.", 404)
    return v | {
        "bank_accounts": rows(cur, "SELECT * FROM vendor_bank_accounts WHERE vendor_id = %s ORDER BY added_at DESC", vendor_id),
        "contacts": rows(cur, "SELECT * FROM vendor_contacts WHERE vendor_id = %s ORDER BY added_at DESC", vendor_id),
        "purchase_orders": rows(cur, """SELECT o.*, coalesce((SELECT sum(amount) FROM invoices i WHERE i.po_id = o.po_id), 0) AS billed
                                        FROM purchase_orders o WHERE vendor_id = %s ORDER BY order_date DESC, po_id DESC LIMIT 50""", vendor_id)}


def only_manager(user, what):
    if user["role"] != "MANAGER":
        raise Refused(f"Only the manager can {what}.", 403)


def add_vendor(cur, user, v):
    """Register a vendor. A box that was not ticked is saved as "not verified", and the rules then ask for a person."""
    only_manager(user, "register a vendor")
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('add vendor'))")     # two managers must not add the same vendor at once
    same = one(cur, "SELECT vendor_id, vendor_name FROM vendors WHERE regexp_replace(lower(vendor_name), '[^[:alnum:]]', '', 'g') = regexp_replace(lower(%s), '[^[:alnum:]]', '', 'g')",
               v["vendor_name"])
    if same:
        raise Refused(f"{same['vendor_name']} is already registered as {same['vendor_id']}.")
    other = one(cur, "SELECT vendor_id, vendor_name FROM vendor_bank_accounts JOIN vendors USING (vendor_id) WHERE account_number = %s", v["account_number"])
    if other:
        raise Refused(f"This bank account already belongs to {other['vendor_name']} ({other['vendor_id']}). Two vendors with one account is a common sign of fraud.")
    now, n = datetime.now(), one(cur, "SELECT nextval('new_ids') AS n")["n"]
    vid, known = f"V{n}", now if v["identity_checked"] else None
    cur.execute("INSERT INTO vendors VALUES (%s,%s,%s,%s,%s)", (vid, v["vendor_name"], v["category"], now, v["identity_checked"]))
    cur.execute("INSERT INTO vendor_bank_accounts VALUES (%s,%s,%s,%s,%s,%s)", (f"B{n}", vid, v["account_number"], v["ifsc"], now, now if v["bank_checked"] else None))
    for channel in ("PHONE", "EMAIL"):
        if v.get(channel.lower()):
            cur.execute("INSERT INTO vendor_contacts VALUES (%s,%s,%s,%s,%s,%s)", (f"C{n}{channel[0]}", vid, channel, v[channel.lower()], now, known))
    audit(cur, "VENDOR_ADDED", user["username"], {"vendor_id": vid} | v)
    return vid


def add_order(cur, user, vendor_id, o):
    only_manager(user, "add a purchase order")
    vendor(cur, vendor_id)
    total = o["quantity"] * o["unit_price"]
    if total >= 10**12:
        raise Refused("The order total is too large.", 422)
    if not rows(cur, "INSERT INTO purchase_orders VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING po_id",
                o["po_id"], vendor_id, o["item"], o["quantity"], o["unit_price"], total, o["order_date"]):
        raise Refused(f"Purchase order {o['po_id']} already exists.")
    audit(cur, "ORDER_ADDED", user["username"], {"vendor_id": vendor_id, "approved_amount": str(total)} | {k: str(x) for k, x in o.items()})


def set_up_by(cur, vendor_id, username):
    """Did this person register the vendor or add one of its orders? The audit log cannot be edited, so it is the record."""
    return one(cur, "SELECT 1 AS x FROM audit_log WHERE event IN ('VENDOR_ADDED', 'ORDER_ADDED') AND actor = %s AND details->>'vendor_id' = %s LIMIT 1", username, vendor_id)


def submit(cur, user, p, model, version, now=None):
    """A new invoice and its payment request. p: a dict of the form fields."""
    if not one(cur, "SELECT 1 AS x FROM vendors WHERE vendor_id = %s", p["vendor_id"]):
        raise Refused("Unknown vendor.", 422)
    if set_up_by(cur, p["vendor_id"], user["username"]):    # or one person could invent a vendor and pay it
        raise Refused("You registered this vendor or its order, so someone else must submit its bills.", 403)
    if p.get("po_id") and not one(cur, "SELECT 1 AS x FROM purchase_orders WHERE po_id = %s", p["po_id"]):
        raise Refused("This purchase order does not exist.", 422)
    doc = bill_for(cur, p)
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (p["vendor_id"],))    # two copies sent at once must see each other
    now = now or datetime.now()
    n = one(cur, "SELECT nextval('new_ids') AS n")["n"]
    cur.execute("INSERT INTO invoices VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (f"I{n}", p["invoice_number"], p["vendor_id"], p.get("po_id"), p["quantity"], p["unit_price"], p["invoice_amount"],
                 p["invoice_date"], p["due_date"], now))
    cur.execute("INSERT INTO payments VALUES (%s,%s,%s,%s,%s,%s,'PENDING',%s)",
                (f"P{n}", f"I{n}", p["payment_amount"], p["destination_account"], p["destination_ifsc"], now, user["user_id"]))
    said = {k: str(v) for k, v in p.items() if v is not None and k not in ("document_id", "verified")}
    if doc:
        cur.execute("UPDATE documents SET payment_id = %s WHERE document_id = %s", (f"P{n}", doc["document_id"]))
        said |= {"bill": doc["filename"], "bill_sha256": doc["sha256"], "changed_from_bill": changed(doc["suggested"], p)}
    audit(cur, "SUBMITTED", user["username"], said, f"P{n}")
    assess_payment(cur, f"P{n}", model, version, "AegisPay")
    return f"P{n}"


# ---------- bills ----------
MAX_BILL = 10_000_000


def read_bill(cur, user, data, filename):
    """Read an uploaded bill, keep it, and return suggestions for the form. Nothing is submitted here."""
    if not data or len(data) > MAX_BILL:
        raise Refused("The file is empty." if not data else "The file is over 10 MB.", 422)
    try:
        boxes, preview, how = bills.read(data)
    except bills.UnreadableBill as e:
        raise Refused(str(e), 422) from e
    found = bills.suggest(boxes, [(v["vendor_id"], v["vendor_name"]) for v in rows(cur, "SELECT vendor_id, vendor_name FROM vendors")])
    digest = hashlib.sha256(data).hexdigest()
    used = [r["payment_id"] for r in rows(cur, "SELECT payment_id FROM documents WHERE sha256 = %s AND payment_id IS NOT NULL ORDER BY document_id", digest)]
    d = one(cur, "INSERT INTO documents (filename, sha256, content, preview, suggested, uploaded_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING document_id",
            filename, digest, data, preview, Jsonb(found), user["user_id"])
    return {"document_id": d["document_id"], "filename": filename, "how": how, "fields": found, "already_used_for": used}


def bill_for(cur, p):
    """The uploaded bill behind this form, only if the clerk says it was compared with the form."""
    if not p.get("document_id"):
        return None
    if not p.get("verified"):
        raise Refused("Compare every field with the bill and tick the box first.", 422)
    d = one(cur, "SELECT document_id, payment_id, filename, sha256, suggested FROM documents WHERE document_id = %s FOR UPDATE", p["document_id"])
    if not d:
        raise Refused("This bill was not found. Upload it again.", 422)
    if d["payment_id"]:
        raise Refused(f"This upload was already used for {d['payment_id']}.")
    return d


def changed(suggested, p):
    """{field: [read from the bill, entered by the clerk]} where the two differ."""
    out = {}
    for f, s in suggested.items():
        a, b = s["value"], p.get(f)
        same = str(a) == str(b) if not isinstance(a, (int, float)) or b is None else abs(float(a) - float(b)) < .005
        if a is not None and not same:
            out[f] = [str(a), None if b is None else str(b)]
    return out


def bill_image(cur, document_id):
    d = one(cur, "SELECT preview FROM documents WHERE document_id = %s", document_id)
    if not d:
        raise Refused("This bill was not found.", 404)
    return bytes(d["preview"])


# ---------- the demo bank ----------
OPENING_BALANCE = 200_000_000
WHY_NOT = {"HELD": "AegisPay has paused this payment. Another clerk or the manager must review it first.",
           "BLOCKED": "AegisPay has blocked this payment. Only the manager can release it.",
           "REJECTED": "This payment was rejected and will not be paid.", "PAID": "This payment has already been paid."}


def pay(cur, user, payment_id):
    """Send the money. Returns (transfer, None) or (None, reason). A refusal is recorded too, so it must not raise."""
    p = payment(cur, payment_id, lock=True)
    if p["status"] != "RELEASED":
        reason = WHY_NOT.get(p["status"], "AegisPay has not checked this payment yet.")
        audit(cur, "PAY_REFUSED", user["username"], {"status": p["status"], "reason": reason}, payment_id)
        return None, reason
    t = one(cur, """INSERT INTO bank_transfers (transfer_id, payment_id, account_number, ifsc, amount, paid_by)
                    VALUES ('UTR' || nextval('transfer_ids'), %s, %s, %s, %s, %s) RETURNING *""",
            payment_id, p["destination_account"], p["destination_ifsc"], p["amount"], user["user_id"])
    audit(cur, "PAID", user["username"], {"transfer_id": t["transfer_id"], "amount": str(p["amount"]), "account": p["destination_account"]}, payment_id)
    return t, None


def bank(cur, page=1, size=10):
    n = one(cur, "SELECT count(*) AS n, coalesce(sum(amount), 0) AS paid FROM bank_transfers")
    return {"balance": OPENING_BALANCE - n["paid"], "paid": n["paid"], "total": n["n"], "page": page,
            "transfers": rows(cur, """SELECT t.*, v.vendor_name, u.username FROM bank_transfers t JOIN payments USING (payment_id) JOIN invoices USING (invoice_id)
                                      JOIN vendors v USING (vendor_id) LEFT JOIN users u ON u.user_id = t.paid_by ORDER BY paid_at DESC, transfer_id DESC LIMIT %s OFFSET %s""",
                              size, (page - 1) * size),
            "refused": rows(cur, "SELECT audit_id, payment_id, actor, details, created_at FROM audit_log WHERE event = 'PAY_REFUSED' ORDER BY audit_id DESC LIMIT 10")}


# ---------- looking at a payment ----------
LATEST = """LEFT JOIN LATERAL (SELECT * FROM risk_assessments r WHERE r.payment_id = p.payment_id ORDER BY assessment_id DESC LIMIT 1) a ON TRUE"""


def payment(cur, payment_id, lock=False):
    p = one(cur, f"""SELECT p.*, i.invoice_number, i.vendor_id, i.po_id, i.quantity, i.unit_price, i.amount AS invoice_amount, i.invoice_date,
                            i.due_date, i.received_at, v.vendor_name, v.category, v.registered_at, v.kyc_verified, u.username AS submitted_by_name
                     FROM payments p JOIN invoices i USING (invoice_id) JOIN vendors v USING (vendor_id) LEFT JOIN users u ON u.user_id = p.submitted_by
                     WHERE payment_id = %s {'FOR UPDATE OF p' if lock else ''}""", payment_id)
    if not p:
        raise Refused("Payment not found.", 404)
    return p


def latest(cur, payment_id):
    a = one(cur, "SELECT * FROM risk_assessments WHERE payment_id = %s ORDER BY assessment_id DESC LIMIT 1", payment_id)
    if not a:
        raise Refused("This payment was made before AegisPay was installed, so it was never assessed.")
    return a


def contacts(cur, p):
    bank = one(cur, "SELECT added_at FROM vendor_bank_accounts WHERE vendor_id = %s AND account_number = %s AND added_at <= %s ORDER BY added_at DESC LIMIT 1",
               p["vendor_id"], p["destination_account"], p["requested_at"])
    first = one(cur, "SELECT min(added_at) AS t FROM vendor_bank_accounts WHERE vendor_id = %s", p["vendor_id"])["t"]
    changed = bank["added_at"] if bank and bank["added_at"] != first else None if bank else p["requested_at"]
    c = frame(cur, "SELECT * FROM vendor_contacts WHERE vendor_id = %s", p["vendor_id"])
    return channels.review(c, p["vendor_id"], p["requested_at"], changed)


def details(cur, payment_id):
    p = payment(cur, payment_id)
    a = one(cur, "SELECT * FROM risk_assessments WHERE payment_id = %s ORDER BY assessment_id DESC LIMIT 1", payment_id)
    out = {"payment": p, "assessment": a, "contacts": contacts(cur, p).to_dict("records"),
           "purchase_order": one(cur, "SELECT * FROM purchase_orders WHERE po_id = %s", p["po_id"]),
           "history": rows(cur, """SELECT p.payment_id, p.amount, p.requested_at, p.status FROM payments p JOIN invoices i USING (invoice_id)
                                   WHERE vendor_id = %s AND requested_at <= %s ORDER BY requested_at DESC LIMIT 30""", p["vendor_id"], p["requested_at"]),
           "bank_accounts": rows(cur, "SELECT * FROM vendor_bank_accounts WHERE vendor_id = %s AND added_at <= %s ORDER BY added_at", p["vendor_id"], p["requested_at"]),
           "bill": one(cur, "SELECT document_id, filename, suggested FROM documents WHERE payment_id = %s", payment_id),
           "transfer": one(cur, "SELECT transfer_id, paid_at FROM bank_transfers WHERE payment_id = %s", payment_id),
           "audit": rows(cur, "SELECT * FROM audit_log WHERE payment_id = %s ORDER BY audit_id", payment_id)}
    if a:
        facts = facts_from_json(a["facts"])
        useful = whatif.relevant(facts)
        out["factors"] = rows(cur, "SELECT rule, points, minimum_decision, reason FROM risk_factors WHERE assessment_id = %s ORDER BY factor_id", a["assessment_id"])
        out["checks"] = [{"id": c, "label": label, "needs_contact": needs, "relevant": c in useful} for c, (label, _, needs) in whatif.CHECKS.items()]
        out["policy"] = POLICY | one(cur, "SELECT settings FROM policies WHERE policy_id = %s", a["policy_id"])["settings"]
        out["reviews"] = rows(cur, "SELECT r.*, u.username FROM reviews r JOIN users u ON u.user_id = r.reviewer_id WHERE assessment_id = %s ORDER BY review_id", a["assessment_id"])
    return out


# ---------- What-If and replay ----------
def safe_contact(cur, p, contact_id):
    try:
        return channels.confirm(contacts(cur, p), contact_id)
    except channels.UnsafeChannel as e:
        raise Refused(str(e)) from e


def what_if(cur, user, payment_id, model, checks, change, contact_id):
    p, a = payment(cur, payment_id), latest(cur, payment_id)
    settings = POLICY | one(cur, "SELECT settings FROM policies WHERE policy_id = %s", a["policy_id"])["settings"]
    check_policy(settings | change)
    facts = facts_from_json(a["facts"])
    limit_facts = None
    if change.get("approval_limit", settings["approval_limit"]) != settings["approval_limit"]:
        x = pd.DataFrame([facts], index=[payment_id])
        limit_facts = replay.with_limit(x, vendor_tables(cur, p["vendor_id"]), change["approval_limit"]).iloc[0].to_dict()
    contact = safe_contact(cur, p, contact_id) if "bank_confirmed" in checks else None
    try:
        before, after, diff = whatif.simulate(facts, model if a["model_version"] else None, checks, change, settings, contact, limit_facts)
    except ValueError as e:
        raise Refused(str(e), 422) from e
    cur.execute("INSERT INTO simulations (assessment_id, user_id, changed_conditions, simulated_score, simulated_decision) VALUES (%s,%s,%s,%s,%s)",
                (a["assessment_id"], user["user_id"], Jsonb({"checks": checks, "policy": change, "contact_id": contact_id}), after["score"], after["decision"]))
    return {"before": before, "after": after, "diff": diff}


def replay_policy(cur, model, change):
    """Replays every payment AegisPay has assessed. Fraud numbers appear only for payments whose outcome is known."""
    _, now = policy(cur)
    check_policy(now | change)
    got = rows(cur, """SELECT DISTINCT ON (a.payment_id) a.payment_id, a.facts, i.vendor_id, k.is_fraud FROM risk_assessments a
                       JOIN payments p USING (payment_id) JOIN invoices i USING (invoice_id) LEFT JOIN known_outcomes k USING (payment_id)
                       ORDER BY a.payment_id, a.assessment_id DESC""")
    if not got:
        raise Refused("There are no assessed payments to replay yet.")
    ids = [r["payment_id"] for r in got]
    x = pd.DataFrame([facts_from_json(r["facts"]) for r in got], index=ids)
    known = pd.Series([r["is_fraud"] for r in got], ids)
    tables = None
    if (now | change)["approval_limit"] != now["approval_limit"]:
        who = list({r["vendor_id"] for r in got})
        tables = {"invoices": frame(cur, "SELECT * FROM invoices WHERE vendor_id = ANY(%s) ORDER BY received_at, invoice_id", who),
                  "payments": frame(cur, "SELECT p.payment_id, p.invoice_id, p.amount, p.requested_at FROM payments p JOIN invoices USING (invoice_id) WHERE vendor_id = ANY(%s)", who)}
        x = replay.with_limit(x, tables, now["approval_limit"])
    out = replay.replay(x, model, change, tables, known.astype(float) if known.notna().any() else None, now)
    return out | {"stricter": out["stricter"][:200], "looser": out["looser"][:200], "outcomes_known": int(known.notna().sum())}


# ---------- human review ----------
def review(cur, user, payment_id, decision, comments, checks, contact_id):
    p = payment(cur, payment_id, lock=True)
    if p["status"] not in ("HELD", "BLOCKED"):
        raise Refused(f"This payment is {p['status'].lower()}, so there is nothing to review.")
    if p["submitted_by"] == user["user_id"]:
        raise Refused("You submitted this payment, so someone else must review it.", 403)
    a = latest(cur, payment_id)
    if unknown := set(checks) - set(whatif.CHECKS):
        raise Refused(f"Unknown checks: {sorted(unknown)}", 422)
    contact = None
    if decision == "APPROVE":
        if p["status"] == "BLOCKED" and user["role"] != "MANAGER":
            raise Refused("Only the manager can release a blocked payment.", 403)
        if "bank_confirmed" in whatif.relevant(facts_from_json(a["facts"])):
            if "bank_confirmed" not in checks or not contact_id:
                raise Refused("The bank account is in doubt. Confirm it with the vendor through a safe contact before releasing this payment.")
        if "bank_confirmed" in checks:
            contact = safe_contact(cur, p, contact_id)
    cur.execute("INSERT INTO reviews (assessment_id, reviewer_id, decision, checks_done, contact_id, comments) VALUES (%s,%s,%s,%s,%s,%s)",
                (a["assessment_id"], user["user_id"], decision, Jsonb(checks), contact["contact_id"] if contact else None, comments))
    cur.execute("UPDATE payments SET status = %s WHERE payment_id = %s", ("RELEASED" if decision == "APPROVE" else "REJECTED", payment_id))
    if contact:                                           # the next payment to this account need not start from zero
        cur.execute("""UPDATE vendor_bank_accounts SET verified_at = now() WHERE vendor_id = %s AND account_number = %s AND verified_at IS NULL""",
                    (p["vendor_id"], p["destination_account"]))
    audit(cur, "REVIEWED", user["username"], {"decision": decision, "was": p["status"], "checks": checks, "comments": comments,
                                              "contact_used": f"{contact['channel']} {contact['value']}" if contact else None}, payment_id)


# ---------- lists ----------
def dashboard(cur, user):
    n = one(cur, f"""SELECT count(*) AS assessed, count(*) FILTER (WHERE p.status = 'RELEASED') AS released, count(*) FILTER (WHERE p.status = 'PAID') AS paid,
                       coalesce(sum(p.amount) FILTER (WHERE p.status = 'RELEASED'), 0) AS money_ready, count(*) FILTER (WHERE p.status = 'HELD') AS held,
                       count(*) FILTER (WHERE p.status = 'BLOCKED') AS blocked, count(*) FILTER (WHERE p.status = 'REJECTED') AS rejected,
                       coalesce(sum(p.amount) FILTER (WHERE p.status IN ('HELD','BLOCKED')), 0) AS money_waiting,
                       coalesce(sum(p.amount) FILTER (WHERE p.status = 'REJECTED'), 0) AS money_rejected
                     FROM payments p WHERE NOT imported AND status <> 'PENDING'""")
    return n | {
        "imported": one(cur, "SELECT count(*) AS n FROM payments WHERE imported")["n"],
        **one(cur, "SELECT count(*) AS vendors, count(*) FILTER (WHERE NOT kyc_verified) AS vendors_unverified FROM vendors"),
        "decisions": rows(cur, "SELECT decision, count(*) AS n FROM (SELECT DISTINCT ON (payment_id) decision FROM risk_assessments ORDER BY payment_id, assessment_id DESC) d GROUP BY 1"),
        "by_day": rows(cur, """SELECT requested_at::date AS day, a.decision, count(*) AS n FROM payments p JOIN risk_assessments a USING (payment_id)
                               GROUP BY 1, 2 ORDER BY 1 DESC LIMIT 120"""),
        "reasons": rows(cur, "SELECT rule, count(*) AS n FROM risk_factors WHERE minimum_decision IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 8"),
        "mine": listing(cur, "MINE", size=1, user=user)["total"], "urgent": listing(cur, "MINE", size=5, user=user)["items"]}


def listing(cur, status="", search="", page=1, size=25, user=None):
    """status MINE is what this user can settle: held payments, blocked ones for the manager, never their own."""
    where, args = ["NOT p.imported"], []
    if status == "MINE":
        where.append("p.status = ANY(%s) AND p.submitted_by IS DISTINCT FROM %s")
        args += [["HELD", "BLOCKED"] if user["role"] == "MANAGER" else ["HELD"], user["user_id"]]
    elif status == "WAITING":
        where.append("p.status IN ('HELD','BLOCKED')")
    elif status:
        where.append("p.status = %s")
        args.append(status)
    if search:
        where.append("(p.payment_id ILIKE %s OR i.invoice_number ILIKE %s OR v.vendor_name ILIKE %s OR v.vendor_id ILIKE %s)")
        args += [like(search)] * 4
    base = f"FROM payments p JOIN invoices i USING (invoice_id) JOIN vendors v USING (vendor_id) {LATEST} WHERE " + " AND ".join(where)
    order = "a.risk_score DESC, p.requested_at DESC" if status in ("WAITING", "MINE") else "p.requested_at DESC"
    return {"total": one(cur, "SELECT count(*) AS n " + base, *args)["n"], "page": page,
            "items": rows(cur, f"""SELECT p.payment_id, p.amount, p.requested_at, p.status, i.invoice_number, v.vendor_id, v.vendor_name, a.risk_score,
                                   a.decision, a.explanation->>'summary' AS summary {base} ORDER BY {order}, p.payment_id LIMIT %s OFFSET %s""",
                          *args, size, (page - 1) * size)}


def reports(cur):
    stopped = "(SELECT DISTINCT ON (payment_id) payment_id, decision, risk_score FROM risk_assessments ORDER BY payment_id, assessment_id DESC) a"
    return {
        "weeks": rows(cur, """SELECT * FROM (SELECT date_trunc('week', requested_at)::date AS week, count(*) AS n, sum(amount) AS money FROM payments
                              WHERE NOT imported GROUP BY 1 ORDER BY 1 DESC LIMIT 8) w ORDER BY week"""),
        "scores": rows(cur, f"SELECT least(risk_score / 10, 9)::int AS band, count(*) AS n FROM {stopped} WHERE decision <> 'APPROVE' GROUP BY 1 ORDER BY 1"),
        "vendors": rows(cur, f"""SELECT v.vendor_id, v.vendor_name, count(*) AS n FROM {stopped} JOIN payments USING (payment_id) JOIN invoices USING (invoice_id) JOIN vendors v USING (vendor_id)
                                 WHERE decision <> 'APPROVE' GROUP BY 1, 2 ORDER BY 3 DESC, 2 LIMIT 6"""),
        "reasons": rows(cur, "SELECT rule, count(*) AS n FROM risk_factors WHERE minimum_decision IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 8")}


def like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def directory(cur, search, identity, page, size=10):
    where = "(vendor_id ILIKE %s OR vendor_name ILIKE %s)" + {"yes": " AND kyc_verified", "no": " AND NOT kyc_verified"}.get(identity, "")
    args = [like(search)] * 2
    return {"total": one(cur, "SELECT count(*) AS n FROM vendors WHERE " + where, *args)["n"], "page": page,
            "items": rows(cur, f"""SELECT vendor_id, vendor_name, category, registered_at, kyc_verified,
                                     (SELECT count(*) FROM payments p JOIN invoices i USING (invoice_id) WHERE i.vendor_id = v.vendor_id AND p.status IN ('HELD', 'BLOCKED')) AS waiting
                                   FROM vendors v WHERE {where} ORDER BY waiting DESC, vendor_name, vendor_id LIMIT %s OFFSET %s""", *args, size, (page - 1) * size)}


def audit_entries(cur, search, actor, event, page, size=10):
    where, args = ["TRUE"], []
    for sql, value in (("payment_id ILIKE %s", search and like(search)), ("actor = %s", actor), ("event = %s", event)):
        if value:
            where.append(sql)
            args.append(value)
    where = " AND ".join(where)
    return {"total": one(cur, "SELECT count(*) AS n FROM audit_log WHERE " + where, *args)["n"], "page": page,
            "actors": [r["actor"] for r in rows(cur, "SELECT DISTINCT actor FROM audit_log ORDER BY 1")],
            "items": rows(cur, f"SELECT * FROM audit_log WHERE {where} ORDER BY audit_id DESC LIMIT %s OFFSET %s", *args, size, (page - 1) * size)}


def verify_audit(cur):
    n = one(cur, "SELECT count(*) AS entries, (SELECT row_hash FROM audit_log ORDER BY audit_id DESC LIMIT 1) AS latest_hash FROM audit_log")
    bad = [r["audit_id"] for r in rows(cur, "SELECT audit_id FROM audit_violations ORDER BY 1 LIMIT 100")]
    return n | {"intact": not bad, "broken_entries": bad}
