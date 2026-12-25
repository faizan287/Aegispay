"""Sanity check: is the dataset too easy? Runs crude rules and compares them with ground truth.
These are NOT AegisPay's detection rules, only a difficulty probe."""
from pathlib import Path
import pandas as pd

D = Path(__file__).parent / "generated"
rd = lambda n, *dates: pd.read_csv(D / f"{n}.csv", parse_dates=list(dates), dtype={"account_number": str, "destination_account": str})
inv, pay = rd("invoices", "received_at"), rd("payments", "requested_at")
po, acc, gt = rd("purchase_orders"), rd("vendor_bank_accounts", "added_at", "verified_at"), rd("ground_truth")
d = (pay.merge(inv.drop(columns="amount"), on="invoice_id").merge(po[["po_id", "approved_amount"]], on="po_id", how="left")
     .merge(acc[["account_number", "verified_at"]], left_on="destination_account", right_on="account_number")
     .merge(gt, on="payment_id").sort_values("requested_at", kind="stable"))
assert len(d) == len(pay) == len(inv)
assert (d.requested_at >= d.received_at).all(), "payment requested before its invoice arrived"

r = pd.DataFrame(index=d.index)
r["duplicate"] = d.duplicated(["vendor_id", "invoice_number"])
r["bank_change"] = d.verified_at.isna() | (d.verified_at > d.requested_at)
r["po_mismatch"] = d.amount > d.approved_amount * 1.04
past = d.groupby("vendor_id").amount.transform(lambda s: s.shift().expanding(5).median())
r["abnormal_amount"] = d.amount > 3 * past
r["invoice_split"] = False
for _, x in d.groupby("vendor_id"):
    s = x.sort_values("received_at").set_index("received_at").amount
    ids = x.sort_values("received_at").index
    tot, n = s.rolling("7D").sum(), s.rolling("7D").count()
    r.loc[ids, "invoice_split"] = ((s < 1e5) & (tot > 1e5) & (n > 1)).values

y = d.is_fraud == 1
print(f"{'probe rule':<18}{'recall on its type':>20}{'precision (any fraud)':>24}")
for c in r:
    print(f"{c:<18}{r[c][d.fraud_type == c].mean():>20.0%}{y[r[c]].mean():>24.0%}")
hit = r.any(axis=1)
print(f"\nAll rules together: precision {y[hit].mean():.0%}, recall {hit[y].mean():.0%}, false-positive rate {hit[~y].mean():.1%}")
print("Recall by fraud type:"); print(hit[y].groupby(d.fraud_type[y]).mean().map("{:.0%}".format).to_string())

odd = (d.requested_at.dt.hour >= 21) | (d.requested_at.dt.hour < 5)
print(f"\nOdd-hour requests: {odd[y].mean():.0%} of fraud, {odd[~y].mean():.0%} of honest payments")

# Does a contact change close to the bank change separate takeovers from honest changes?
con = rd("vendor_contacts", "added_at", "verified_at")
bank = acc[acc.duplicated("vendor_id")]                       # accounts after the vendor's first one
evil = set(d[d.fraud_type == "bank_change"].destination_account)
new = con[con.duplicated(["vendor_id", "channel"])]
m = bank.merge(new[["vendor_id", "added_at"]], on="vendor_id", suffixes=("", "_c"))
near = set(m[(m.added_at - m.added_at_c).dt.total_seconds().div(86400).between(0, 7)].account_id)
for name, b in bank.groupby(bank.account_number.isin(evil)):
    print(f"{'Takeover' if name else 'Honest'} bank changes: {len(b)}, contact also changed in the week before: "
          f"{b.account_id.isin(near).mean():.0%}")

# Why poison-safe learning matters: compare a baseline that learns from everything with a frozen one.
g = d.groupby("vendor_id").amount
learns = d.amount > 1.8 * g.transform(lambda s: s.shift().rolling(5, min_periods=5).median())
frozen = d.amount > 1.8 * g.transform(lambda s: s.head(6).median())
slow = d.fraud_type == "slow_inflation"
print("\nSlowly rising fraud: caught / honest payments flagged")
for n, f in (("learns from everything", learns), ("frozen old baseline", frozen)):
    print(f"  {n:<24}{f[slow].mean():>5.0%} / {f[~y].mean():.1%}")
