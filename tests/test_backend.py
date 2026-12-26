"""Needs an empty PostgreSQL database that may be wiped:
    AEGIS_TEST_DB=postgresql://user@localhost/aegis_test python -m pytest tests/test_backend.py"""
import os
from concurrent.futures import ThreadPoolExecutor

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

PW = {"admin": "admin-test-pw", "reviewer": "reviewer-test-pw"}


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
                assert client.request(m, path.replace("{payment_id}", "P1").replace("{vendor_id}", "V1")).status_code == 401, path
    assert seen >= 14
    assert client.post("/api/login", json={"username": "admin", "password": "nope"}).status_code == 401


def test_passwords_and_tokens_are_not_stored_readable(as_):
    dump = str(sql("SELECT * FROM users")) + str(sql("SELECT * FROM sessions"))
    assert not any(p in dump for p in PW.values()) and as_["admin"]["Authorization"][7:] not in dump


def test_honest_payment_is_released_and_logged(client, as_, new_vendor):
    d = send(client, as_["reviewer"], new_vendor[2])
    assert d["payment"]["status"] == "RELEASED" and d["assessment"]["decision"] == "APPROVE", d["assessment"]["explanation"]
    assert [a["event"] for a in d["audit"]] == ["SUBMITTED", "ASSESSED"]


def test_duplicate_is_blocked_and_only_admin_can_release(client, as_, new_vendor):
    send(client, as_["reviewer"], new_vendor[2])
    d = send(client, as_["reviewer"], new_vendor[2])
    pid = d["payment"]["payment_id"]
    assert d["payment"]["status"] == "BLOCKED"
    ok = {"decision": "APPROVE", "comments": "Two separate deliveries", "checks": ["not_a_duplicate"]}
    other = send(client, as_["admin"], new_vendor[2])["payment"]["payment_id"]          # not the reviewer's own payment
    r = client.post(f"/api/payments/{other}/review", json=ok, headers=as_["reviewer"])
    assert r.status_code == 403 and "Only an admin" in r.json()["detail"]
    r = client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["admin"])
    assert r.status_code == 200 and r.json()["payment"]["status"] == "RELEASED"
    assert client.post(f"/api/payments/{pid}/review", json=ok, headers=as_["admin"]).status_code == 409


def test_two_copies_sent_together_cannot_both_pass(client, as_, new_vendor):
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda _: send(client, as_["reviewer"], new_vendor[2])["payment"]["status"], range(2)))
    assert sorted(got) == ["BLOCKED", "RELEASED"]


def test_takeover_needs_the_safe_contact(client, as_, new_vendor):
    v, n, body = new_vendor
    d = send(client, as_["reviewer"], takeover(v, n, body))
    url = f"/api/payments/{d['payment']['payment_id']}"
    assert d["payment"]["status"] in ("HELD", "BLOCKED")
    assert {c["value"]: c["safe"] for c in d["contacts"]} == {"old": True, "attacker": False}
    say = dict(decision="APPROVE", comments="Vendor confirmed it")
    admin = as_["admin"]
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
    pid = send(client, as_["admin"], takeover(v, n, body))["payment"]["payment_id"]
    r = client.post(f"/api/payments/{pid}/review", json=dict(decision="REJECT", comments="Looks wrong"), headers=as_["admin"])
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


def test_a_failed_request_leaves_nothing_behind(client, as_, new_vendor, monkeypatch):
    count = lambda: sql("SELECT (SELECT count(*) FROM payments), (SELECT count(*) FROM invoices), (SELECT count(*) FROM audit_log)")  # noqa: E731
    before = count()

    def boom(*a, **k):
        raise service.Refused("broken on purpose")
    monkeypatch.setattr(service, "assess_payment", boom)
    assert client.post("/api/payments", json=new_vendor[2], headers=as_["admin"]).status_code == 409
    assert count() == before


def test_bad_input_is_refused(client, as_, new_vendor):
    for bad in (dict(payment_amount="-5"), dict(vendor_id="NOPE"), dict(po_id="NOPE"), dict(due_date="2001-01-01"), dict(quantity=0)):
        assert client.post("/api/payments", json=new_vendor[2] | bad, headers=as_["admin"]).status_code == 422, bad


def test_policy_rights_validation_and_replay(client, as_):
    ask = dict(changes={"po_tolerance_pct": 8}, reason="Freight costs went up")
    assert client.post("/api/policy", json=ask, headers=as_["reviewer"]).status_code == 403
    for bad in ({"hold_from": 90}, {"po_tolerance_pct": -1}, {"nonsense": 1}, {"fraud_hold": 3}):
        assert client.post("/api/policy", json=ask | dict(changes=bad), headers=as_["admin"]).status_code == 422, bad
    same = client.post("/api/policy/replay", json={"changes": {}}, headers=as_["reviewer"]).json()
    assert same["old"] == same["new"]
    assert 0 < same["outcomes_known"] < same["old"]["payments"]          # payments entered in the app have no known answer
    assert same["old"]["fraud_stopped"] + same["old"]["fraud_missed"] + same["old"]["honest_delayed"] <= same["outcomes_known"]
    r = client.post("/api/policy/replay", json={"changes": {"hold_from": 15, "approval_limit": 60000}}, headers=as_["reviewer"])
    assert r.status_code == 200 and r.json()["new"]["approved"] < r.json()["old"]["approved"]
    old = client.get("/api/policy", headers=as_["admin"]).json()
    new = client.post("/api/policy", json=ask, headers=as_["admin"]).json()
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
    h = as_["reviewer"]
    d = client.get("/api/dashboard", headers=h).json()
    assert d["assessed"] == d["released"] + d["held"] + d["blocked"] + d["rejected"]
    w = client.get("/api/payments?status=WAITING", headers=h).json()
    scores = [i["risk_score"] for i in w["items"]]
    assert w["total"] == d["held"] + d["blocked"] and scores == sorted(scores, reverse=True)
    assert client.get("/api/payments?search=%25", headers=h).json()["total"] == 0           # % is text, not a wildcard
    assert client.get("/api/payments/NOPE", headers=h).status_code == 404


def test_importing_another_companys_file(client, as_):
    text = "Supplier No,Bill No,Bill Date,Bill Amt\n" + "\n".join(f"S1,B-{i},2025-01-{i + 1:02d},{1000 + i}" for i in range(9)) + "\nS1,B-3,2025-01-20,1003\nS1,B-50,2025-01-21,abc\n"
    s = client.post("/api/import/suggest", json={"text": text}, headers=as_["reviewer"]).json()
    assert s["rows"] == 11 and "Bill Amt" in s["columns"]
    m = {"vendor_id": "Supplier No", "invoice_number": "Bill No", "invoice_date": "Bill Date", "amount": "Bill Amt"}
    before = sql("SELECT count(*) FROM invoices")
    r = client.post("/api/import/assess", json={"text": text, "mapping": m}, headers=as_["reviewer"])
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["accepted"] == 10 and r["rejected"] == 1 and r["decisions"].get("BLOCK") == 1 and r["items"][0]["decision"] == "BLOCK"
    assert sql("SELECT count(*) FROM invoices") == before
    assert client.post("/api/import/assess", json={"text": text, "mapping": {}}, headers=as_["reviewer"]).status_code == 422


def test_logout_and_lockout(client):
    t = client.post("/api/login", json={"username": "reviewer", "password": PW["reviewer"]}).json()["token"]
    h = {"Authorization": "Bearer " + t}
    assert client.get("/api/me", headers=h).status_code == 200
    client.post("/api/logout", headers=h)
    assert client.get("/api/me", headers=h).status_code == 401
    codes = [client.post("/api/login", json={"username": "ghost", "password": "x"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_tampering_is_detected(client, as_):
    """Runs last: it breaks the log on purpose, as someone with full database rights could."""
    assert client.get("/api/audit/verify", headers=as_["admin"]).json()["intact"]
    sql("ALTER TABLE audit_log DISABLE TRIGGER USER")
    sql("UPDATE audit_log SET actor = 'nobody' WHERE audit_id = (SELECT min(audit_id) + 3 FROM audit_log)")
    sql("ALTER TABLE audit_log ENABLE TRIGGER USER")
    r = client.get("/api/audit/verify", headers=as_["admin"]).json()
    assert not r["intact"] and r["broken_entries"]
