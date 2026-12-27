"""Create the database tables and fill them with the synthetic company.

    python -m backend.seed            refuses if the database already has tables
    python -m backend.seed --reset    deletes everything in it first

Payments before the start date are history: the company paid them before AegisPay was installed.
Payments after it go through the firewall, so the app has real decisions to show.
"""
import os
import secrets
import sys
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

from aegispay.explain import explain
from aegispay.features import build, load
from aegispay.models import MODEL_DIR, load_model
from aegispay.risk import POLICY, assess

from . import service as s
from .config import database_url

ROOT = Path(__file__).parents[1]
START = pd.Timestamp("2025-12-01")
LOGINS = {"clerk1": "CLERK", "clerk2": "CLERK", "manager": "MANAGER"}


def seed(url, folder=ROOT / "data/generated", reset=False, start=START, passwords=None, only_vendors=None):
    t = {n: pd.read_csv(Path(folder) / f"{n}.csv", dtype=str, keep_default_na=False)
         for n in ("vendors", "vendor_bank_accounts", "vendor_contacts", "purchase_orders", "invoices", "payments", "ground_truth")}
    if only_vendors is not None:
        for n in ("vendors", "vendor_bank_accounts", "vendor_contacts", "purchase_orders", "invoices"):
            t[n] = t[n][t[n].vendor_id.isin(only_vendors)]
        t["payments"] = t["payments"][t["payments"].invoice_id.isin(t["invoices"].invoice_id)]
        t["ground_truth"] = t["ground_truth"][t["ground_truth"].payment_id.isin(t["payments"].payment_id)]
    # Passwords come from the environment, or are made up here and shown once. None are written in the code.
    passwords = passwords or {n: os.environ.get(f"AEGIS_{n.upper()}_PASSWORD") or secrets.token_urlsafe(9) for n in LOGINS}
    model = version = None
    if (MODEL_DIR / "fraud_model.joblib").exists():
        model, version = load_model(), "1"
    with psycopg.connect(url) as c, c.cursor() as cur:
        if s.one(cur, "SELECT to_regclass('payments') AS t")["t"]:
            if not reset:
                raise SystemExit("This database already has AegisPay tables. Use --reset to delete them and start again.")
            cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        cur.execute((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        for name, role in LOGINS.items():
            cur.execute("INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)", (name, s.hash_password(passwords[name]), role))
        policy_id = s.one(cur, "INSERT INTO policies (settings) VALUES (%s) RETURNING policy_id", Jsonb(POLICY))["policy_id"]
        pay = t["payments"]
        old = pd.to_datetime(pay.requested_at) < start
        t["payments"] = pay.assign(status=old.map({True: "PAID", False: "PENDING"}), imported=old)
        t["known_outcomes"] = t.pop("ground_truth")[["payment_id", "is_fraud"]].assign(source="synthetic data")
        for n, df in t.items():
            with cur.copy(f"COPY {n} ({', '.join(df.columns)}) FROM STDIN") as copy:
                for r in df.itertuples(index=False):
                    copy.write_row([None if v == "" else str(v) for v in r])
        # One order per vendor that nobody has billed yet, so an honest invoice can be entered in the app.
        cur.execute("""INSERT INTO purchase_orders SELECT 'PO' || nextval('new_ids'), vendor_id, item, quantity, unit_price, approved_amount, current_date - 7
                       FROM (SELECT DISTINCT ON (vendor_id) * FROM purchase_orders ORDER BY vendor_id, order_date DESC, po_id) o""")
        s.audit(cur, "INSTALLED", "AegisPay", {"imported_payments": int(old.sum()), "data": "synthetic"})

        live = pay[~old].sort_values("requested_at")
        tables = load(folder)
        who = tables["invoices"].set_index("invoice_id").vendor_id.reindex(live.invoice_id).unique()
        x = build(tables, vendors=who).loc[live.payment_id] if len(live) else pd.DataFrame()
        prob, odd = (model.probability(x), model.anomaly(x)) if model and len(x) else ([None] * len(x),) * 2
        for pid, p, o in zip(x.index, prob, odd):
            row, p, o = x.loc[[pid]], None if p is None else float(p), None if o is None else float(o)
            a = assess(row.iloc[0].to_dict(), p, o)
            s.save(cur, pid, policy_id, version, row, a, p, o, explain(row, model, a, probability=p, anomaly=o), "AegisPay")
        # December is over: what was approved has been paid. What was stopped still waits for a person.
        cur.execute("""INSERT INTO bank_transfers SELECT 'UTR' || nextval('transfer_ids'), payment_id, destination_account, destination_ifsc, amount, NULL, requested_at
                       FROM (SELECT * FROM payments WHERE status = 'RELEASED' ORDER BY requested_at, payment_id) p""")
    return passwords, int(old.sum()), len(live)


if __name__ == "__main__":
    pw, history, live = seed(database_url(), reset="--reset" in sys.argv)
    print(f"{history} past payments imported, {live} payments checked by the firewall")
    print("Logins (shown only now):", ", ".join(f"{u} / {p}" for u, p in pw.items()))
