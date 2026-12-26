"""What if a kind of fraud was never seen in training? Hide one type at a time, then try to catch it.
Each method may stop 5% of honest payments. Uses July and August."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1]))
from aegispay.models import FraudModel, load_training_data, split_by_time  # noqa: E402

x, when, truth = load_training_data(Path(__file__).parent / "generated")
s, y = split_by_time(x, when, truth), truth.is_fraud
v, types = s["validate"], truth.fraud_type
rows = {}
for t in sorted(set(types) - {"none"}):
    learn = s["train"][types[s["train"]] != t]
    a, b = FraudModel().fit(x.loc[learn], y[learn]), FraudModel(use_anomaly=False).fit(x.loc[learn], y[learn])
    hidden, honest = (types[v] == t).to_numpy(), (y[v] == 0).to_numpy()
    caught = lambda q: (q[hidden] > np.quantile(q[honest], .95)).mean()
    rows[t] = {"cases": hidden.sum(), "Isolation Forest": caught(a.anomaly(x.loc[v])),
               "XGBoost without forest": caught(b.probability(x.loc[v])), "XGBoost + forest": caught(a.probability(x.loc[v]))}
out = pd.DataFrame(rows).T
print(out.round(2).to_string()); print("average", out.iloc[:, 1:].mean().round(2).to_dict())
