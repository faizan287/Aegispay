"""Where the database is: the DATABASE_URL variable, or the .env file that backend.setup writes."""
import os
from pathlib import Path

ENV = Path(__file__).parents[1] / ".env"


def database_url():
    if url := os.environ.get("DATABASE_URL"):
        return url
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("AegisPay does not know its database yet. Run this first:  python -m backend.setup")
