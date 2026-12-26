"""The risk engine: rules + both models -> one score from 0 to 100 -> APPROVE, HOLD or BLOCK.

    score = rule points (0-60) + XGBoost points (0-30) + Isolation Forest points (0-10)

Some findings carry a minimum decision (see rules.py). The score is then lifted to that decision's range, so the
number and the decision can never disagree. The models together give at most 40 points, so a model alone can
HOLD a payment but can never BLOCK it.
"""
import math
from dataclasses import asdict, dataclass, field

from . import rules

POLICY = rules.POLICY | {
    "hold_from": 30,              # below: APPROVE
    "block_above": 70,            # above: BLOCK
    "fraud_hold": .3,             # XGBoost probability that is enough for HOLD by itself
    "unusual_hold": 99,           # Isolation Forest score that is enough for HOLD by itself
}
XGB_POINTS, FOREST_POINTS, FOREST_FROM = 30, 10, 90      # the forest gives points only for the strangest 10%


@dataclass
class Assessment:
    score: int
    decision: str
    rule_points: int
    fraud_points: float
    unusual_points: float
    lifted: bool                  # True when a minimum decision raised the score
    low_confidence: bool          # new vendor: there is little history to judge by
    findings: list = field(default_factory=list)
    not_checked: list = field(default_factory=list)

    def as_dict(self):
        return asdict(self)


def decide(score, policy):
    return "BLOCK" if score > policy["block_above"] else "HOLD" if score >= policy["hold_from"] else "APPROVE"


def assess(facts, probability=None, anomaly=None, policy=None):
    """Assess one payment. probability (0-1) or anomaly (0-100) is None when that model is not available."""
    p = POLICY | (policy or {})
    if not 0 < p["hold_from"] < p["block_above"] < 100:
        raise ValueError("Thresholds must satisfy 0 < hold_from < block_above < 100")
    found, skipped = rules.run(facts, p), rules.not_checked(facts)
    rule_points, _ = rules.summary(found)
    fraud = unusual = 0.0
    if probability is None:
        skipped.append("fraud model")
    else:
        fraud = XGB_POINTS * probability
        if probability >= p["fraud_hold"]:
            found.append(rules.Finding("model_fraud", round(fraud), f"Resembles past fraud (estimated {probability:.0%} likely)", "HOLD"))
    if anomaly is None:
        skipped.append("unusual-payment model")
    else:
        unusual = FOREST_POINTS * max(0, anomaly - FOREST_FROM) / (100 - FOREST_FROM)
        if anomaly >= p["unusual_hold"]:
            found.append(rules.Finding("model_unusual", round(unusual), f"More unusual than {math.floor(anomaly * 10) / 10}% of past payments", "HOLD"))
    raw = round(rule_points + fraud + unusual)
    _, minimum = rules.summary(found)
    floor = {"BLOCK": p["block_above"] + 1, "HOLD": p["hold_from"], None: 0}[minimum]
    score = max(raw, floor)
    return Assessment(score, decide(score, p), rule_points, round(fraud, 1), round(unusual, 1), score > raw,
                      not facts["history_count"] >= p["new_vendor_payments"], found, skipped)


def assess_all(features, model=None, policy=None):
    """Assess a whole feature table. Returns one row per payment."""
    import pandas as pd
    n = len(features)
    prob = model.probability(features) if model else [None] * n
    odd = model.anomaly(features) if model else [None] * n
    out = [assess(f, a, b, policy).as_dict() for f, a, b in zip(features.to_dict("records"), prob, odd)]
    return pd.DataFrame(out, index=features.index)
