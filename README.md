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

## Data
- `data/generated/`: synthetic, about 21,000 payments, used for training and for measuring accuracy.
- `data/real/bpi2019_sample.csv`: real, anonymised purchase records, used to test different column names and messy data.
  It has no fraud labels, so it cannot measure accuracy. Its limits are listed in `data/real/convert_bpi2019.py`.
  Source: van Dongen, B. (2019), *BPI Challenge 2019*, 4TU.ResearchData, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
  https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1. Changed: converted to one row per invoice and sampled by vendor.

`ground_truth.csv` holds the answers: use it for training labels and evaluation, never as model input.
