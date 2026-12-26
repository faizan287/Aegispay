"""The two machine-learning models.

1. Isolation Forest asks "is this payment unusual?". It never sees the fraud labels.
2. XGBoost asks "does this look like past fraud?". It learns from labels.

They stay separate. We tested feeding the forest score into XGBoost (use_anomaly=True): it caught no more
fraud, and it hid the forest's own strength, noticing kinds of fraud that were never in the training data.

The answer is an ESTIMATED fraud probability. It is evidence for the risk engine, not proof of fraud.
"""
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from xgboost import XGBClassifier

from .features import MEANING

FEATURES = [f for f in MEANING if f != "drift_vs_swing"]      # that one is only for the slow-rise rule
ANOMALY = "anomaly_score"
# The forest must not call a vendor strange just for being new, or for being a frequent supplier.
FOREST_FACTS = [f for f in FEATURES if f not in ("history_count", "vendor_age_days")]
MODEL_DIR = Path(__file__).parents[1] / "models"

# The estimated risk may only move in the sensible direction for these facts. Without this, a model can
# learn by accident that verifying an account RAISES risk, which would make the What-If screen absurd.
DIRECTION = {
    **dict.fromkeys(["dup_exact", "dup_similar", "dup_same_bill", "po_wrong_vendor", "po_over_pct", "price_over_pct", "quantity_over_pct",
                     "split_suspect", "bank_unknown", "bank_unverified", "bank_shared", "contact_changed_near_bank", "paid_vs_invoiced",
                     "amount_vs_recent", "amount_vs_old", "amount_vs_trusted", "drift_vs_trusted", "odd_hour"], 1),
    "vendor_kyc": -1, "trusted_channels": -1,
    # SHAP showed the first model treating a long payment history as a sign of fraud, a side effect of where the
    # synthetic fraud was planted. A longer relationship must never count against a vendor.
    "history_count": -1, "vendor_age_days": -1,
}


class FraudModel:
    def __init__(self, seed=42, use_anomaly=False, **params):
        self.use_anomaly = use_anomaly
        self.forest = IsolationForest(n_estimators=200, random_state=seed)
        self.columns = FEATURES + [ANOMALY] * use_anomaly
        # Shallow trees and a slow learning rate: there are only a few hundred fraud examples.
        # No class weighting: it would inflate the probabilities that become risk points.
        self.booster = XGBClassifier(**dict(n_estimators=300, max_depth=4, learning_rate=.05, subsample=.8, colsample_bytree=.8,
                                           min_child_weight=5, reg_lambda=2, eval_metric="logloss", random_state=seed, n_jobs=int(os.environ.get("OMP_NUM_THREADS", 4)),
                                           monotone_constraints={c: DIRECTION.get(c, 0) for c in self.columns}) | params)

    def fit(self, x, y):
        self.middle = x[FOREST_FACTS].median().fillna(0)   # the forest cannot read blanks; XGBoost can
        seen = x[FOREST_FACTS].fillna(self.middle)
        self.forest.fit(seen)
        self.normal = np.sort(-self.forest.score_samples(seen))
        self.booster.fit(self.inputs(x), y)
        return self

    def anomaly(self, x):
        """0-100: the share of training payments that were less unusual than this one."""
        raw = -self.forest.score_samples(x[FOREST_FACTS].fillna(self.middle))
        return 100 * np.searchsorted(self.normal, raw) / len(self.normal)

    def inputs(self, x):
        x = x[FEATURES]
        return (x.assign(**{ANOMALY: self.anomaly(x)}) if self.use_anomaly else x)[self.columns]

    def probability(self, x):
        return self.booster.predict_proba(self.inputs(x))[:, 1]

    def save(self, folder=MODEL_DIR, **about):
        Path(folder).mkdir(exist_ok=True)
        joblib.dump(self, Path(folder) / "fraud_model.joblib")
        (Path(folder) / "about.json").write_text(json.dumps(about, indent=2))


def load_model(folder=MODEL_DIR):
    """Only load a file you created yourself: joblib files can run code when opened."""
    return joblib.load(Path(folder) / "fraud_model.joblib")


def split_by_time(x, when, truth):
    """Train on the past, test on the future, as in real use. A fraud case that runs across a border would put
    half of its invoices on each side, so its earlier half is removed."""
    parts, borders = {}, {"train": ("2025-01-01", "2025-07-01"), "validate": ("2025-07-01", "2025-09-01"), "test": ("2025-09-01", "2100-01-01")}
    last = when.groupby(truth.case_id).max().reindex(truth.case_id).set_axis(x.index)
    for name, (a, b) in borders.items():
        parts[name] = x.index[(when >= a) & (when < b) & ~(last >= b)]
    return parts


def load_training_data(folder):
    x = pd.read_csv(Path(folder) / "features.csv", index_col=0)
    when = pd.read_csv(Path(folder) / "payments.csv", index_col=0, parse_dates=["requested_at"]).requested_at.loc[x.index]
    return x, when, pd.read_csv(Path(folder) / "ground_truth.csv", index_col=0).loc[x.index]
