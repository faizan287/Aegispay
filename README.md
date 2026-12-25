# Aegispay

AI-powered adaptive payment firewall for detecting suspicious payments and invoice manipulation.
College mini project, CSE (Data Science), Acharya Institute of Technology.

## Status
Done: synthetic dataset (including odd-hour requests, slowly rising invoices and vendor contact history) and PostgreSQL schema. Detection, scoring, API and website are not built yet.

## Run
Needs Python 3 with `pandas` and `numpy`, and PostgreSQL 13+.

```bash
python data/generate.py          # writes data/generated/*.csv
python data/check.py             # crude difficulty check
createdb aegispay
psql -d aegispay -f db/schema.sql
psql -d aegispay -f db/load.sql
```

All data is synthetic. `ground_truth.csv` holds the answers: use it for training labels and evaluation, never as model input.
