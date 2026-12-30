"""Needs an empty PostgreSQL database that may be wiped:
    AEGIS_TEST_DB=postgresql://user@localhost/aegis_test python -m pytest tests/test_backend.py"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

URL = os.environ.get("AEGIS_TEST_DB")
if not URL:
    pytest.skip("AEGIS_TEST_DB is not set", allow_module_level=True)

import psycopg  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from aegispay.features import build, load  # noqa: E402
from backend import service  # noqa: E402
from backend.seed import seed  # noqa: E402
from tests.conftest import DATA  # noqa: E402

PW = {"manager": "manager-test-pw", "clerk1": "clerk1-test-pw", "clerk2": "clerk2-test-pw"}


class Clock(datetime):
    """The tests start at the hour in START. A request at night rightly scores higher, so the real hour must not decide."""
    START = 11
    began = datetime.now()

    @classmethod
    def now(cls, tz=None):
        return cls.began.replace(hour=cls.START, minute=0) + (datetime.now() - cls.began)


@pytest.fixture(scope="module", autouse=True)
def daytime():
    with pytest.MonkeyPatch.context() as m:
        m.setattr(service, "datetime", Clock)
        yield


@pytest.fixture(scope="module")
def client():
    assert "test" in URL.rsplit("/", 1)[-1], "refusing to wipe a database without 'test' in its name"
    pay = pd.read_csv(DATA / "payments.csv", dtype=str).merge(pd.read_csv(DATA / "invoices.csv", dtype=str)[["invoice_id", "vendor_id"]], on="invoice_id")
    keep = set(pay[pay.requested_at >= "2025-12-01"].vendor_id.unique()[:60]) | {"V00001"}
    seed(URL, DATA, reset=True, passwords=PW, only_vendors=keep)
    os.environ["DATABASE_URL"] = URL
    from backend.api import app
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def as_(client):
    heads = {}
    for name, pw in PW.items():
        r = client.post("/api/login", json={"username": name, "password": pw})
        heads[name] = {"Authorization": "Bearer " + r.json()["token"]}
    return heads


def sql(q, *args):
    with psycopg.connect(URL) as c, c.cursor() as cur:
        cur.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture
def new_vendor():
    """A clean vendor with 12 honest payments, one order, an old verified phone and an attacker's new one."""
    n = sql("SELECT nextval('new_ids')")[0][0]
    v = f"T{n}"
    sql("INSERT INTO vendors SELECT %s, %s, category, now() - interval '900 days', TRUE FROM vendors LIMIT 1", v, f"Test {n}")
    sql("INSERT INTO vendor_bank_accounts (account_id, vendor_id, account_number, ifsc, added_at, verified_at) VALUES (%s,%s,%s,'TEST0000001', now() - interval '900 days', now() - interval '899 days')", f"BO{n}", v, f"OLD{n}")
    sql("INSERT INTO vendor_contacts (contact_id, vendor_id, channel, value, added_at, verified_at) VALUES (%s,%s,'PHONE','old', now() - interval '900 days', now() - interval '899 days')", f"{n}1", v)
    sql("INSERT INTO purchase_orders VALUES (%s,%s,'Test item',10,1000,10000,current_date - 20)", f"PO{n}", v)
    for i in range(12):
        sql("INSERT INTO invoices VALUES (%s,%s,%s,NULL,10,%s,%s,current_date - %s::int,current_date,now() - %s * interval '1 day')", f"IT{n}{i}", f"A-{i}", v, 1000 + i, 10000 + 10 * i, 400 - 30 * i, 400 - 30 * i)
        sql("INSERT INTO payments (payment_id,invoice_id,amount,destination_account,destination_ifsc,requested_at,status,imported) VALUES (%s,%s,%s,%s,'TEST0000001',now() - %s * interval '1 day','RELEASED',TRUE)", f"PT{n}{i}", f"IT{n}{i}", 10000 + 10 * i, f"OLD{n}", 399 - 30 * i)
    today = str(pd.Timestamp.now().date())
    return v, n, dict(vendor_id=v, invoice_number=f"NEW-{n}", po_id=f"PO{n}", quantity=10, unit_price="1000", invoice_amount="10000", payment_amount="10000",
                      invoice_date=today, due_date=today, destination_account=f"OLD{n}", destination_ifsc="TEST0000001")


def takeover(v, n, body):
    sql("INSERT INTO vendor_bank_accounts (account_id, vendor_id, account_number, ifsc, added_at) VALUES (%s,%s,%s,'TEST0000009', now() - interval '2 days')", f"BN{n}", v, f"NEW{n}")
    sql("INSERT INTO vendor_contacts (contact_id, vendor_id, channel, value, added_at) VALUES (%s,%s,'PHONE','attacker', now() - interval '3 days')", f"{n}2", v)
    return body | dict(destination_account=f"NEW{n}", destination_ifsc="TEST0000009")


def send(client, who, body):
    r = client.post("/api/payments", json=body, headers=who)
    assert r.status_code == 201, r.text
    return r.json()


def test_login_is_required_everywhere(client):
    from backend.api import app
    open_paths = {"/api/login"}
    seen = 0
    for path, methods in app.openapi()["paths"].items():
        for m in methods:
            if path not in open_paths:
                seen += 1
                assert client.request(m, path.replace("{payment_id}", "P1").replace("{document_id}", "1").replace("{vendor_id}", "V1")).status_code == 401, path
    assert seen >= 18
    assert client.post("/api/login", json={"username": "manager", "password": "nope"}).status_code == 401


def test_passwords_and_tokens_are_not_stored_readable(as_):
    dump = str(sql("SELECT * FROM users")) + str(sql("SELECT * FROM sessions"))
    assert not any(p in dump for p in PW.values()) and as_["manager"]["Authorization"][7:] not in dump


def test_honest_payment_is_released_and_logged(client, as_, new_vendor):
    d = send(client, as_["clerk1"], new_vendor[2])
    assert d["payment"]["status"] == "RELEASED" and d["assessment"]["decision"] == "APPROVE", d["assessment"]["explanation"]
    assert [a["event"] for a in d["audit"]] == ["SUBMITTED", "ASSESSED"]


def test_duplicate_is_blocked_and_only_the_manager_can_release(client, as_, new_vendor):
    send(client, as_["clerk1"], new_vendor[2])
    d = send(client, as_["clerk1"], new_vendor[2])
    pid = d["payment"]["payment_id"]
    assert d["payment"]["status"] == "BLOCKED"
    ok = {"decision": "APPROVE", "comments": "Two separate deliveries", "checks": ["not_a_duplicate"]}
    other = send(client, as_["manager"], new_vendor[2])["payment"]["payment_id"]          # not the reviewer's own payment
    r = client.post(f"/api/payments/{other}/review", json=ok, headers=as_["clerk1"])
    assert r.status_code == 403 and "Only the manager" in r.json()["detail"]
    r = client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["manager"])
    assert r.status_code == 200 and r.json()["payment"]["status"] == "RELEASED"
    assert client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["manager"]).status_code == 409


def test_two_copies_sent_together_cannot_both_pass(client, as_, new_vendor):
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda _: send(client, as_["clerk1"], new_vendor[2])["payment"]["status"], range(2)))
    assert sorted(got) == ["BLOCKED", "RELEASED"]


def test_takeover_needs_the_safe_contact(client, as_, new_vendor):
    v, n, body = new_vendor
    d = send(client, as_["clerk1"], takeover(v, n, body))
    url = f"/api/payments/{d['payment']['payment_id']}"
    assert d["payment"]["status"] in ("HELD", "BLOCKED")
    assert {c["value"]: c["safe"] for c in d["contacts"]} == {"old": True, "attacker": False}
    say = dict(decision="APPROVE", comments="Vendor confirmed it")
    admin = as_["manager"]
    assert client.post(url + "/review", json=say, headers=admin).status_code == 409
    r = client.post(url + "/review", json=say | dict(checks=["bank_confirmed"], contact_id=f"{n}2"), headers=admin)
    assert r.status_code == 409 and "cannot be used" in r.json()["detail"]
    assert client.post(url + "/what-if", json=dict(checks=["bank_confirmed"], contact_id=f"{n}2"), headers=admin).status_code == 409
    w = client.post(url + "/what-if", json=dict(checks=["bank_confirmed"], contact_id=f"{n}1"), headers=admin).json()
    assert w["after"]["score"] < w["before"]["score"] == d["assessment"]["risk_score"]
    assert client.get(url, headers=admin).json()["payment"]["status"] == d["payment"]["status"]      # What-If changed nothing
    r = client.post(url + "/review", json=say | dict(checks=["bank_confirmed"], contact_id=f"{n}1"), headers=admin)
    assert r.status_code == 200 and r.json()["payment"]["status"] == "RELEASED"
    assert sql("SELECT verified_at FROM vendor_bank_accounts WHERE account_number = %s", f"NEW{n}")[0][0] is not None


def test_nobody_reviews_their_own_payment(client, as_, new_vendor):
    v, n, body = new_vendor
    pid = send(client, as_["manager"], takeover(v, n, body))["payment"]["payment_id"]
    r = client.post(f"/api/payments/{pid}/review", json=dict(decision="REJECT", comments="Looks wrong"), headers=as_["manager"])
    assert r.status_code == 403


@pytest.mark.parametrize("attack, message", [
    ("UPDATE payments SET status = 'RELEASED' WHERE payment_id = %s", "approving review"),
    ("UPDATE payments SET amount = 1 WHERE payment_id = %s", "cannot be changed"),
    ("UPDATE payments SET imported = TRUE WHERE payment_id = %s", "cannot be changed"),
    ("DELETE FROM audit_log WHERE payment_id = %s", "audit"), ("UPDATE audit_log SET actor = 'x' WHERE payment_id = %s", "audit")])
def test_database_itself_refuses_a_bypass(client, attack, message):
    pid = sql("SELECT payment_id FROM payments WHERE status = 'HELD' LIMIT 1")[0][0]
    with pytest.raises(psycopg.Error, match=message):
        sql(attack, pid)


def upload(client, who, data, name="bill.pdf"):
    return client.post(f"/api/bills?filename={name}", content=data, headers=who | {"Content-Type": "application/octet-stream"})


def a_bill(n, **more):
    from data.make_bills import pdf
    day = pd.Timestamp.now()
    return pdf(dict(vendor=f"Test {n}", invoice_number=f"NEW-{n}", po_id=f"PO{n}", item="Test item", quantity=10, unit_price=1000.0, invoice_amount=10000.0,
                    invoice_date=day, due_date=day + pd.Timedelta(days=30), account=f"99{n}0000", ifsc="TEST0000001") | more)


def test_paying_follows_the_firewall(client, as_, new_vendor):
    v, n, body = new_vendor
    pid = send(client, as_["clerk1"], body)["payment"]["payment_id"]
    before = client.get("/api/bank", headers=as_["clerk1"]).json()["balance"]
    d = client.post(f"/api/payments/{pid}/pay", headers=as_["clerk1"])
    assert d.status_code == 200 and d.json()["payment"]["status"] == "PAID" and d.json()["transfer"]["transfer_id"].startswith("UTR")
    assert before - client.get("/api/bank", headers=as_["clerk1"]).json()["balance"] == 10000
    again = client.post(f"/api/payments/{pid}/pay", headers=as_["clerk1"])
    assert again.status_code == 409 and "already been paid" in again.json()["detail"]


def test_a_stopped_payment_is_paid_only_after_the_right_person_releases_it(client, as_, new_vendor):
    v, n, body = new_vendor
    pid = send(client, as_["clerk1"], body | dict(unit_price="1300", invoice_amount="13000", payment_amount="13000"))["payment"]["payment_id"]
    status = client.get(f"/api/payments/{pid}", headers=as_["clerk1"]).json()["payment"]["status"]
    assert status == "HELD"
    r = client.post(f"/api/payments/{pid}/pay", headers=as_["manager"])
    assert r.status_code == 409 and "paused" in r.json()["detail"]
    log = client.get(f"/api/payments/{pid}", headers=as_["clerk1"]).json()["audit"]
    assert log[-1]["event"] == "PAY_REFUSED" and log[-1]["actor"] == "manager"              # the attempt stays on record
    ok = dict(decision="APPROVE", comments="Price rise confirmed by buyer", checks=["order_corrected"])
    assert client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["clerk1"]).status_code == 403
    assert client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["clerk2"]).status_code == 200
    assert client.post(f"/api/payments/{pid}/pay", headers=as_["clerk1"]).json()["payment"]["status"] == "PAID"


def test_a_night_request_gets_extra_points(client, as_, new_vendor, monkeypatch):
    rules = lambda d: [f["rule"] for f in d["factors"]]
    assert "odd_hour" not in rules(send(client, as_["clerk1"], new_vendor[2]))
    monkeypatch.setattr(service, "datetime", type("Night", (Clock,), {"now": classmethod(lambda c, tz=None: Clock.now() + timedelta(hours=12))}))
    assert "odd_hour" in rules(send(client, as_["clerk1"], new_vendor[2] | dict(invoice_number="N-9")))


def test_double_click_on_pay_pays_once(client, as_, new_vendor):
    pid = send(client, as_["clerk1"], new_vendor[2])["payment"]["payment_id"]
    with ThreadPoolExecutor(3) as pool:
        codes = sorted(pool.map(lambda _: client.post(f"/api/payments/{pid}/pay", headers=as_["clerk1"]).status_code, range(3)))
    assert codes == [200, 409, 409] and sql("SELECT count(*) FROM bank_transfers WHERE payment_id = %s", pid)[0][0] == 1


def test_the_bank_itself_refuses(client, as_, new_vendor):
    held = sql("SELECT payment_id, destination_account, destination_ifsc, amount FROM payments WHERE status = 'HELD' LIMIT 1")[0]
    add = "INSERT INTO bank_transfers (transfer_id, payment_id, account_number, ifsc, amount) VALUES ('X', %s, %s, %s, %s)"
    with pytest.raises(psycopg.Error, match="not released"):
        sql(add, *held)
    with pytest.raises(psycopg.Error, match="only the bank"):
        sql("UPDATE payments SET status = 'PAID' WHERE payment_id = %s", held[0])
    d = send(client, as_["clerk1"], new_vendor[2])["payment"]
    for change in ((d["destination_account"], 1), ("ATTACKER", d["amount"])):
        with pytest.raises(psycopg.Error, match="not the payment that was checked"):
            sql(add, d["payment_id"], change[0], d["destination_ifsc"], change[1])
    with pytest.raises(psycopg.Error, match="only the bank"):
        sql("UPDATE payments SET status = 'PAID' WHERE payment_id = %s", d["payment_id"])
    assert client.post(f"/api/payments/{d['payment_id']}/pay", headers=as_["clerk1"]).status_code == 200
    for query in ("UPDATE bank_transfers SET amount = 1 WHERE payment_id = %s", "DELETE FROM bank_transfers WHERE payment_id = %s"):
        with pytest.raises(psycopg.Error, match="a transfer cannot be changed"):
            sql(query, d["payment_id"])


def test_bill_fills_the_form_but_a_clerk_must_verify(client, as_, new_vendor):
    v, n, body = new_vendor
    sql("UPDATE vendors SET vendor_name = %s WHERE vendor_id = %s", f"Test {n}", v)
    data = a_bill(n)
    r = upload(client, as_["clerk1"], data)
    assert r.status_code == 201, r.text
    got = {k: f["value"] for k, f in r.json()["fields"].items()}
    assert got["vendor_id"] == v and got["po_id"] == f"PO{n}" and got["invoice_amount"] == 10000 and got["destination_account"] == f"99{n}0000"
    doc = r.json()["document_id"]
    assert client.get(f"/api/bills/{doc}/image", headers=as_["clerk1"]).content[:4] == b"\x89PNG"
    assert sql("SELECT count(*) FROM payments p JOIN invoices i USING (invoice_id) WHERE invoice_number = %s", f"NEW-{n}")[0][0] == 0     # reading submits nothing
    form = body | dict(document_id=doc)
    r = client.post("/api/payments", json=form, headers=as_["clerk1"])
    assert r.status_code == 422 and "Compare every field" in r.json()["detail"]
    d = send(client, as_["clerk1"], form | dict(verified=True))
    assert d["bill"]["document_id"] == doc
    assert d["audit"][0]["details"]["changed_from_bill"] == {"destination_account": [f"99{n}0000", f"OLD{n}"], "due_date": [got["due_date"], body["due_date"]]}
    assert client.post("/api/payments", json=form | dict(verified=True), headers=as_["clerk1"]).status_code == 409
    assert upload(client, as_["clerk2"], data).json()["already_used_for"] == [d["payment"]["payment_id"]]


def test_files_that_are_not_bills(client, as_):
    from PIL import Image
    import io
    blank = io.BytesIO()
    Image.new("RGB", (300, 300), "white").save(blank, "PNG")
    for data in (b"", b"hello", b"%PDF-1.4 broken", b"<svg onload=alert(1)>", blank.getvalue()):
        r = upload(client, as_["clerk1"], data)
        assert r.status_code == 422, (data[:10], r.text)
    assert client.get("/api/bills/999999/image", headers=as_["clerk1"]).status_code == 404


def test_a_failed_request_leaves_nothing_behind(client, as_, new_vendor, monkeypatch):
    count = lambda: sql("SELECT (SELECT count(*) FROM payments), (SELECT count(*) FROM invoices), (SELECT count(*) FROM audit_log)")  # noqa: E731
    before = count()

    def boom(*a, **k):
        raise service.Refused("broken on purpose")
    monkeypatch.setattr(service, "assess_payment", boom)
    assert client.post("/api/payments", json=new_vendor[2], headers=as_["manager"]).status_code == 409
    assert count() == before


def test_bad_input_is_refused(client, as_, new_vendor):
    for bad in (dict(payment_amount="-5"), dict(vendor_id="NOPE"), dict(po_id="NOPE"), dict(due_date="2001-01-01"), dict(quantity=0)):
        assert client.post("/api/payments", json=new_vendor[2] | bad, headers=as_["manager"]).status_code == 422, bad


def test_policy_rights_validation_and_replay(client, as_):
    ask = dict(changes={"po_tolerance_pct": 8}, reason="Freight costs went up")
    assert client.post("/api/policy", json=ask, headers=as_["clerk1"]).status_code == 403
    for bad in ({"hold_from": 90}, {"po_tolerance_pct": -1}, {"nonsense": 1}, {"fraud_hold": 3}):
        assert client.post("/api/policy", json=ask | dict(changes=bad), headers=as_["manager"]).status_code == 422, bad
    same = client.post("/api/policy/replay", json={"changes": {}}, headers=as_["clerk1"]).json()
    assert same["old"] == same["new"]
    assert 0 < same["outcomes_known"] < same["old"]["payments"]          # payments entered in the app have no known answer
    assert same["old"]["fraud_stopped"] + same["old"]["fraud_missed"] + same["old"]["honest_delayed"] <= same["outcomes_known"]
    r = client.post("/api/policy/replay", json={"changes": {"hold_from": 15, "approval_limit": 60000}}, headers=as_["clerk1"])
    assert r.status_code == 200 and r.json()["new"]["approved"] < r.json()["old"]["approved"]
    old = client.get("/api/policy", headers=as_["manager"]).json()
    new = client.post("/api/policy", json=ask, headers=as_["manager"]).json()
    assert new["policy_id"] == old["policy_id"] + 1 and new["settings"]["po_tolerance_pct"] == 8


def test_live_facts_equal_batch_facts(client):
    """The facts worked out from the database must be the ones the models were trained on."""
    got = sql("SELECT p.payment_id, i.vendor_id FROM payments p JOIN invoices i USING (invoice_id) WHERE NOT imported AND submitted_by IS NULL ORDER BY 1 LIMIT 25")
    vendors = sorted({v for _, v in got})
    batch = build(load(DATA), vendors=vendors)
    with psycopg.connect(URL) as c, c.cursor() as cur:
        for v in vendors:
            t = service.vendor_tables(cur, v)
            t["payments"] = t["payments"].drop(columns="status")
            live = build(t, vendors=[v])
            ids = [p for p, who in got if who == v]
            np.testing.assert_allclose(live.loc[ids].to_numpy(float), batch.loc[ids].to_numpy(float), rtol=1e-9)


def test_lists_and_dashboard(client, as_):
    h = as_["clerk1"]
    d = client.get("/api/dashboard", headers=h).json()
    assert d["assessed"] == d["released"] + d["paid"] + d["held"] + d["blocked"] + d["rejected"]
    w = client.get("/api/payments?status=WAITING", headers=h).json()
    scores = [i["risk_score"] for i in w["items"]]
    assert w["total"] == d["held"] + d["blocked"] and scores == sorted(scores, reverse=True)
    assert client.get("/api/payments?search=%25", headers=h).json()["total"] == 0           # % is text, not a wildcard
    assert client.get("/api/payments/NOPE", headers=h).status_code == 404


def test_directory_audit_filters_and_reports(client, as_, new_vendor):
    h = as_["clerk1"]
    get = lambda path: client.get("/api/" + path, headers=h).json()
    every, yes, no = (get("directory?identity=" + i) for i in ("", "yes", "no"))
    assert every["total"] == yes["total"] + no["total"] and len(every["items"]) <= 10
    assert all(v["kyc_verified"] for v in yes["items"]) and not any(v["kyc_verified"] for v in no["items"])
    assert get("directory?search=%25")["total"] == 0 and get("directory?search=" + every["items"][0]["vendor_id"])["total"] >= 1
    log = get("audit?actor=AegisPay&event=ASSESSED")
    assert log["total"] > 0 and {(e["actor"], e["event"]) for e in log["items"]} == {("AegisPay", "ASSESSED")}
    assert get("audit?search=NOPE")["total"] == 0 and get("audit?actor=' OR 1=1 --")["total"] == 0
    r, d = get("reports"), get("dashboard")
    assert sum(b["n"] for b in r["scores"]) == sum(x["n"] for x in d["decisions"] if x["decision"] != "APPROVE")
    assert len(get("payments?size=3")["items"]) <= 3
    for path in ("directory", "audit", "reports"):
        assert client.get("/api/" + path).status_code == 401


def test_importing_another_companys_file(client, as_):
    text = "Supplier No,Bill No,Bill Date,Bill Amt\n" + "\n".join(f"S1,B-{i},2025-01-{i + 1:02d},{1000 + i}" for i in range(9)) + "\nS1,B-3,2025-01-20,1003\nS1,B-50,2025-01-21,abc\n"
    s = client.post("/api/import/suggest", json={"text": text}, headers=as_["clerk1"]).json()
    assert s["rows"] == 11 and "Bill Amt" in s["columns"]
    m = {"vendor_id": "Supplier No", "invoice_number": "Bill No", "invoice_date": "Bill Date", "amount": "Bill Amt"}
    before = sql("SELECT count(*) FROM invoices")
    r = client.post("/api/import/assess", json={"text": text, "mapping": m}, headers=as_["clerk1"])
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["accepted"] == 10 and r["rejected"] == 1 and r["decisions"].get("BLOCK") == 1 and r["items"][0]["decision"] == "BLOCK"
    assert sql("SELECT count(*) FROM invoices") == before
    assert client.post("/api/import/assess", json={"text": text, "mapping": {}}, headers=as_["clerk1"]).status_code == 422


def test_logout_and_lockout(client):
    t = client.post("/api/login", json={"username": "clerk1", "password": PW["clerk1"]}).json()["token"]
    h = {"Authorization": "Bearer " + t}
    assert client.get("/api/me", headers=h).status_code == 200
    client.post("/api/logout", headers=h)
    assert client.get("/api/me", headers=h).status_code == 401
    codes = [client.post("/api/login", json={"username": "ghost", "password": "x"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_tampering_is_detected(client, as_):
    """Runs last: it breaks the log on purpose, as someone with full database rights could."""
    assert client.get("/api/audit/verify", headers=as_["manager"]).json()["intact"]
    sql("ALTER TABLE audit_log DISABLE TRIGGER USER")
    sql("UPDATE audit_log SET actor = 'nobody' WHERE audit_id = (SELECT min(audit_id) + 3 FROM audit_log)")
    sql("ALTER TABLE audit_log ENABLE TRIGGER USER")
    r = client.get("/api/audit/verify", headers=as_["manager"]).json()
    assert not r["intact"] and r["broken_entries"]


def shop(n, **more):
    return dict(vendor_name=f"Corner Shop {n}", category="Stationery", account_number=f"9000{n}000", ifsc="abcd0123456", phone="98765 43210",
                identity_checked=True, bank_checked=True) | more


def register(client, as_, **more):
    n = sql("SELECT nextval('new_ids')")[0][0]
    r = client.post("/api/vendors", json=shop(n, **more), headers=as_["manager"])
    assert r.status_code == 201, r.text
    v = r.json()["vendor_id"]
    order = dict(po_id=f"SHOP-{n}", item="Notebooks", quantity=20, unit_price="45", order_date=str(pd.Timestamp.now().date()))
    r = client.post(f"/api/vendors/{v}/orders", json=order, headers=as_["manager"])
    assert r.status_code == 201, r.text
    assert r.json()["purchase_orders"][0]["approved_amount"] == 900
    today = order["order_date"]
    return v, n, dict(vendor_id=v, invoice_number="1", po_id=f"SHOP-{n}", quantity=20, unit_price="45", invoice_amount="900", payment_amount="900",
                      invoice_date=today, due_date=today, destination_account=f"9000{n}000", destination_ifsc="ABCD0123456")


def test_a_registered_shop_can_be_paid_but_not_by_who_registered_it(client, as_):
    v, n, body = register(client, as_)
    r = client.post("/api/payments", json=body, headers=as_["manager"])
    assert r.status_code == 403 and "someone else must submit" in r.json()["detail"]
    d = send(client, as_["clerk1"], body)
    assert d["payment"]["status"] == "RELEASED", d["assessment"]["explanation"]
    assert client.post(f"/api/payments/{d['payment']['payment_id']}/pay", headers=as_["clerk1"]).status_code == 200


def test_unchecked_identity_or_other_account_is_held(client, as_):
    _, _, body = register(client, as_, identity_checked=False)
    assert send(client, as_["clerk1"], body)["payment"]["status"] == "HELD"
    _, _, body = register(client, as_)
    assert send(client, as_["clerk1"], body | dict(destination_account="111122223333"))["payment"]["status"] in ("HELD", "BLOCKED")
    v, _, _ = register(client, as_, bank_checked=False)
    assert client.get(f"/api/vendors/{v}", headers=as_["clerk1"]).json()["bank_accounts"][0]["verified_at"] is None


def test_who_and_what_can_be_registered(client, as_, new_vendor):
    order = dict(po_id="X1", item="Pen", quantity=1, unit_price="5", order_date="2025-01-01")
    before = sql("SELECT count(*) FROM vendors")
    assert client.post("/api/vendors", json=shop(555), headers=as_["clerk1"]).status_code == 403
    assert client.post(f"/api/vendors/{new_vendor[0]}/orders", json=order, headers=as_["clerk1"]).status_code == 403
    assert client.post("/api/vendors/NOPE/orders", json=order, headers=as_["manager"]).status_code == 404
    taken = sql("SELECT account_number FROM vendor_bank_accounts WHERE account_number ~ '^[0-9]{12}$' LIMIT 1")[0][0]
    name = sql("SELECT vendor_name FROM vendors WHERE vendor_id = 'V00001'")[0][0]
    for bad, say, code in ((dict(account_number=taken), "already belongs", 409), (dict(vendor_name=name.upper().replace(" ", "  ")), "already registered", 409),
                           (dict(account_number="12AB"), "9 to 18 digits", 422), (dict(ifsc="WRONG"), "IFSC", 422), (dict(phone="call me"), "phone", 422), (dict(email="x"), "email", 422)):
        r = client.post("/api/vendors", json=shop(556, **bad), headers=as_["manager"])
        assert r.status_code == code and say in r.text, r.text
    assert sql("SELECT count(*) FROM vendors") == before
    url = f"/api/vendors/{new_vendor[0]}/orders"
    assert client.post(url, json=order | dict(po_id=f"PO{new_vendor[1]}"), headers=as_["manager"]).status_code == 409
    assert client.post(url, json=order | dict(order_date="2999-01-01"), headers=as_["manager"]).status_code == 422


def test_each_user_sees_what_they_can_settle(client, as_):
    get = lambda who, path: client.get("/api/" + path, headers=as_[who]).json()
    for who, allowed in (("clerk1", {"HELD"}), ("clerk2", {"HELD"}), ("manager", {"HELD", "BLOCKED"})):
        me, mine = get(who, "me"), get(who, "payments?status=MINE&size=100")
        assert mine["total"] > 0 and {p["status"] for p in mine["items"]} <= allowed
        assert [p["risk_score"] for p in mine["items"]] == sorted((p["risk_score"] for p in mine["items"]), reverse=True)
        assert all(get(who, "payments/" + p["payment_id"])["payment"]["submitted_by"] != me["user_id"] for p in mine["items"][:5])
        d = get(who, "dashboard")
        assert d["mine"] == mine["total"] and [p["payment_id"] for p in d["urgent"]] == [p["payment_id"] for p in mine["items"][:5]]
