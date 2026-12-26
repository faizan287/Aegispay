"""How good is the whole system? Usage: python data/evaluate_risk.py [validate|test]
Settings were chosen on validate (July and August). test (September to December) is for the final number."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1]))
from aegispay.models import FraudModel, load_training_data, split_by_time  # noqa: E402
from aegispay.risk import assess_all  # noqa: E402

part = sys.argv[1] if len(sys.argv) > 1 else "validate"
x, when, truth = load_training_data(Path(__file__).parent / "generated")
s = split_by_time(x, when, truth)
learn = s["train"] if part == "validate" else s["train"].union(s["validate"])
t = truth.loc[s[part]]
model, bad = FraudModel().fit(x.loc[learn], truth.is_fraud[learn]), t.is_fraud == 1
for name, m in (("Rules only", None), ("Rules + both models", model)):
    r = assess_all(x.loc[t.index], m)
    stop = r.decision != "APPROVE"
    print(f"\n{name} ({part}: {len(t)} payments, {bad.sum()} fraud)")
    print(f"  fraud stopped {stop[bad].mean():.1%}   honest stopped {stop[~bad].mean():.1%}   stopped that were fraud {bad[stop].mean():.1%}")
    print(pd.crosstab(bad.map({True: "fraud", False: "honest"}).rename("truth"), r.decision).to_string())
print("\nFraud by type"); print(pd.crosstab(t.fraud_type[bad], r.decision[bad], normalize="index").round(2).to_string())
amount = x.amount[t.index]
print(f"\nFraud money: Rs {amount[bad].sum():,.0f} in total, Rs {amount[bad & stop].sum():,.0f} stopped ({amount[bad & stop].sum() / amount[bad].sum():.0%})")
