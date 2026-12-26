"""First-time setup on a new computer:

    python -m backend.setup            creates the database, trains the models and fills in the synthetic company
    python -m backend.setup --reset    the same, but deletes the AegisPay data that is already there

It asks for the PostgreSQL password and keeps the connection in .env, which git ignores.
"""
import argparse
import getpass
import os
import subprocess
import sys
from urllib.parse import quote

import psycopg

from .config import ENV
from .seed import ROOT, seed

NAME = "aegispay"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--reset", action="store_true")
    a.add_argument("--host", default="localhost")
    a.add_argument("--port", type=int, default=5432)
    a.add_argument("--user", default="postgres")
    a = a.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("AegisPay needs Python 3.11 or newer.")

    print(f"PostgreSQL at {a.host}, port {a.port}, user {a.user}")
    password = os.environ.get("PGPASSWORD") or getpass.getpass("PostgreSQL password (nothing appears while you type): ")
    server = f"postgresql://{quote(a.user, safe='')}:{quote(password, safe='')}@{a.host}:{a.port}/"
    try:
        with psycopg.connect(server + "postgres", autocommit=True, connect_timeout=5) as c:
            if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (NAME,)).fetchone():
                c.execute(f"CREATE DATABASE {NAME} ENCODING 'UTF8' TEMPLATE template0")
    except psycopg.OperationalError as e:
        wrong = "password authentication failed" in str(e)
        raise SystemExit("Wrong password for this PostgreSQL user." if wrong else
                         f"Cannot reach PostgreSQL. Is it installed and running, and is the port {a.port}?\n{e}") from None
    with psycopg.connect(server + NAME) as c:
        if c.execute("SELECT to_regclass('payments')").fetchone()[0] and not a.reset:
            raise SystemExit("AegisPay is already set up. Start it with:  python -m uvicorn backend.api:app\n"
                             "To delete its data and start again:  python -m backend.setup --reset")
    ENV.write_text(f"DATABASE_URL={server}{NAME}\n", encoding="utf-8")
    if os.name != "nt":
        ENV.chmod(0o600)

    print("1 of 3: working out the facts for every payment")
    subprocess.run([sys.executable, "-m", "aegispay.features"], cwd=ROOT, check=True)
    print("2 of 3: training the models")
    subprocess.run([sys.executable, "-m", "aegispay.train"], cwd=ROOT, check=True)
    print("3 of 3: filling the database")
    logins, history, live = seed(server + NAME, reset=a.reset)
    print(f"\nDone: {history} past payments imported, {live} checked by the firewall.\n\nWrite these logins down, they are shown only now:")
    for user, pw in logins.items():
        print(f"  {user:<9} {pw}")
    print("\nStart AegisPay:  python -m uvicorn backend.api:app\nThen open        http://localhost:8000")


if __name__ == "__main__":
    main()
