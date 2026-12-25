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
