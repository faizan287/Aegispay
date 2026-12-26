"""How good are the rules alone? Usage: python data/evaluate_rules.py [dev|test]
Limits were chosen on dev (January to August). test (September to December) is for the final number."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1]))
from aegispay.rules import run_all  # noqa: E402

D = Path(__file__).parent / "generated"
part = sys.argv[1] if len(sys.argv) > 1 else "dev"
x = pd.read_csv(D / "features.csv", index_col=0)
when = pd.read_csv(D / "payments.csv", index_col=0, parse_dates=["requested_at"]).requested_at.loc[x.index]
x = x[when < "2025-09-01"] if part == "dev" else x[when >= "2025-09-01"]
g = pd.read_csv(D / "ground_truth.csv", index_col=0).loc[x.index]
r = run_all(x)
stop = r.minimum.notna() | (r.rule_points >= 30)             # held or blocked by rules alone
bad = g.is_fraud == 1
print(f"{part}: {len(x)} payments, {bad.sum()} fraud")
print(f"Fraud stopped (recall)        {stop[bad].mean():.1%}")
print(f"Stopped that were fraud (precision) {bad[stop].mean():.1%}")
print(f"Honest payments stopped       {stop[~bad].mean():.1%}")
print(f"Honest payments BLOCKED       {(r.minimum[~bad] == 'BLOCK').sum()}")
print("\nFraud stopped, by type"); print(stop[bad].groupby(g.fraud_type[bad]).agg(["mean", "size"]).round(2).to_string())
print("\nHonest payments stopped, by situation"); print(stop[~bad].groupby(g.scenario[~bad]).agg(["mean", "size"]).round(3).to_string())
f = r.findings.explode().dropna()
f = pd.DataFrame({"rule": f.map(lambda d: d["rule"]), "fraud": bad.loc[f.index].to_numpy()})
print("\nEach rule: times fired, share that were fraud"); print(f.groupby("rule").fraud.agg(["size", "mean"]).round(2).sort_values("size").to_string())
