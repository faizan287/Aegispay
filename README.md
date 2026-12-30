# Aegispay

AI-powered adaptive payment firewall for detecting suspicious payments and invoice manipulation.
College mini project, CSE (Data Science), Acharya Institute of Technology.

## Status
Done: synthetic dataset (including odd-hour requests, slowly rising invoices and vendor contact history), PostgreSQL schema, column mapping for other companies' CSV files, feature extraction (35 facts per payment), rule-based detection, two ML models (Isolation Forest and XGBoost), the 0-100 risk score with Approve, Hold and Block, explanations, What-If, policy replay, the trusted-channel check, poison-safe learning, and the backend (REST API, payment firewall, human review, audit log), reading invoices from a PDF or photo, a demo bank that pays only what AegisPay allows, and the website.

## Run
These steps rebuild the data and results. To just use the app, go to "Start the app".

```bash
pip install -r requirements.txt
python data/generate.py          # writes data/generated/*.csv
python data/check.py             # crude difficulty check
```

## Use another company's file
```bash
python -m aegispay.mapping data/real/bpi2019_sample.csv
```
This suggests which column is which. A person confirms or corrects it before any data is used.
To teach it more column names, add them to `aegispay/fields.json`. Run the tests with `python -m pytest`.

## Build the features
```bash
python -m aegispay.features      # reads data/generated, writes features.csv there
```
Each payment only uses what was known when it was requested. The meaning of every feature is listed in `aegispay/features.py`.

## Test the rules
```bash
python data/evaluate_rules.py dev     # January to August, used to choose the limits
python data/evaluate_rules.py test    # September to December, for the final number only
```
The rules, their points and their limits are in `aegispay/rules.py`.

## Train and test the models
```bash
python -m aegispay.train                  # trains on January to August, saves to models/
python data/evaluate_models.py validate   # July and August, used to make choices
python data/evaluate_models.py test       # September to December, for the final number only
python data/evaluate_new_fraud.py         # fraud types the models never saw in training
python data/evaluate_poison.py dev        # poison-safe learning, including honest vendors whose prices grow
python data/evaluate_fresh.py             # the fairest result: four new datasets no choice was based on
python data/evaluate_risk.py test         # the whole system: rules + models + decisions
```
Accuracy is measured on synthetic data only.

## Explain a decision
```bash
python -m aegispay.explain P21610
```

## Start the app
You need Python 3.11 or newer and PostgreSQL 13 or newer. In this folder:
```bash
pip install -r requirements.txt
python -m backend.setup
python -m uvicorn backend.api:app
```
Then open http://localhost:8000. The setup asks for your PostgreSQL password, prepares everything, and prints three logins
(`clerk1`, `clerk2` and `manager`) once. After that, only the last command is needed. To start again with fresh data and new logins,
run `python -m backend.setup --reset`. Every API call is listed at http://localhost:8000/docs.

### Who can do what
| Payment | Who can review it |
|---|---|
| Approved | No review needed: the clerk who entered it clicks Pay |
| On hold | The other clerk or the manager, never the person who entered it. Once released, the person who entered it pays it |
| Blocked | Only the manager, and never a payment the manager entered |

No real money moves. The bank is a demo inside this app.

### Try it with the sample bills
Upload these on the "New payment" page, compare the form with the bill, tick the box and check the payment:

| File in `samples/` | Expected |
|---|---|
| `1-honest.pdf` | Approved. Pay it, then upload it again: blocked as a duplicate |
| `2-honest-photo.jpg` | Approved, read from a photo |
| `3-price-too-high.pdf` | Held: 30% above the agreed price |
| `4-changed-bank-account.pdf` | Held: the account is not on record |
| `5-honest.pdf` | Approved |
| `6-honest-photo.jpg` | Approved, read from a photo |
| `7-too-many-items.pdf` | Held: 66 items billed, 55 ordered |
| `8-fake-account-and-price.pdf` | Blocked: account not on record and price 60% too high |

The bills are made up and match the data that `backend.setup` creates.
Requests between 9 PM and 5 AM get extra risk points, so a held bill can become blocked at night.

### Pay a vendor AegisPay does not know
1. Log in as `manager`, open "Vendors", register the vendor and add its purchase order.
2. Log in as `clerk1` and upload the bill. The person who registered the vendor cannot submit its bills.

The built website is in `frontend/dist`. Only if you change `frontend/src` do you need Node.js 22 or newer:
run `npm install` and `npm run build` inside `frontend`.

Backend tests need a second database that may be wiped:
```bash
createdb aegis_test
AEGIS_TEST_DB=postgresql://localhost/aegis_test python -m pytest
```

## Test the bill reader
```bash
pip install -r requirements-dev.txt
python data/evaluate_bills.py 6      # slow: photos are read on the CPU
python data/make_bills.py            # makes the sample bills again
```
It is measured on bill designs made for this project, so expect more mistakes on other companies' bills.
A clerk must compare every field with the bill before a payment can be checked.

## Try a policy on past payments
```bash
python -m aegispay.replay po_tolerance_pct=10
python -m aegispay.replay hold_from=25 fraud_hold=0.2
```
All settings are listed in `POLICY` in `aegispay/rules.py` and `aegispay/risk.py`.

## Data
- `data/generated/`: synthetic, about 21,000 payments, used for training and for measuring accuracy.
- `data/real/bpi2019_sample.csv`: real, anonymised purchase records, used to test different column names and messy data.
  It has no fraud labels, so it cannot measure accuracy. Its limits are listed in `data/real/convert_bpi2019.py`.
  Source: van Dongen, B. (2019), *BPI Challenge 2019*, 4TU.ResearchData, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
  https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1. Changed: converted to one row per invoice and sampled by vendor.

`ground_truth.csv` holds the answers: use it for training labels and evaluation, never as model input.
