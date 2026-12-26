"""Do the models beat the rules? Usage: python data/evaluate_models.py [validate|test]
Every method is allowed to stop the SAME share of honest payments as the rules do, then we compare the fraud caught."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

sys.path.insert(0, str(Path(__file__).parents[1]))
from aegispay.models import FEATURES, FraudModel, load_training_data, split_by_time  # noqa: E402
from aegispay.rules import run_all  # noqa: E402

part = sys.argv[1] if len(sys.argv) > 1 else "validate"
x, when, truth = load_training_data(Path(__file__).parent / "generated")
split = split_by_time(x, when, truth)
learn = split["train"] if part == "validate" else split["train"].union(split["validate"])
check, y = split[part], truth.is_fraud
bad = (y[check] == 1).to_numpy()
r = run_all(x.loc[check])
rules_stop = (r.minimum.notna() | (r.rule_points >= 30)).to_numpy()
budget = rules_stop[~bad].mean()
print(f"{part}: learned from {len(learn)} payments ({y[learn].sum()} fraud), checked on {len(check)} ({bad.sum()} fraud)")

full = FraudModel().fit(x.loc[learn], y[learn])
plain = FraudModel(use_anomaly=False).fit(x.loc[learn], y[learn])
p = full.probability(x.loc[check])
scores = {"Isolation Forest": full.anomaly(x.loc[check]), "XGBoost without forest": plain.probability(x.loc[check]), "XGBoost + forest": p}
types, out = truth.fraud_type[check].to_numpy(), {}


def line(name, stop, score=None):
    out[name] = {"fraud caught": stop[bad].mean(), "honest stopped": stop[~bad].mean(), "precision": bad[stop].mean(),
                 "avg precision": average_precision_score(bad, score) if score is not None else np.nan,
                 **{t: stop[types == t].mean() for t in sorted(set(types) - {"none"})}}


line("Rules", rules_stop, r.rule_points)
for name, s in scores.items():
    line(name, s > np.quantile(s[~bad], 1 - budget), s)
for extra in (.005, .01, .02):                               # rules, plus ML for the payments the rules let through
    cut = np.quantile(p[~bad & ~rules_stop], 1 - extra)
    line(f"Rules + ML (+{extra:.1%})", rules_stop | (p > cut), None)
print(pd.DataFrame(out).round(3).to_string())
bins = pd.cut(p, [0, .05, .2, .4, .6, .8, 1], include_lowest=True)
print("\nCan the probability be trusted?")
print(pd.DataFrame({"said": p, "really fraud": bad}).groupby(bins, observed=True).agg({"said": "mean", "really fraud": ["mean", "size"]}).round(2).to_string())
imp = pd.Series(full.booster.feature_importances_, full.columns).sort_values(ascending=False)
print("\nMost used facts:", ", ".join(f"{k} {v:.2f}" for k, v in imp.head(12).items()))
