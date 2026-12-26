from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from aegispay.features import MEANING, build, load
from aegispay.models import DIRECTION, FEATURES, FraudModel, load_model, split_by_time

DATA = Path(__file__).parents[1] / "data/generated"


@pytest.fixture(scope="module")
def data():
    t = load(DATA)
    x = build(t, vendors=list(t["vendors"].vendor_id.iloc[::5]))
    when = t["payments"].set_index("payment_id").requested_at.loc[x.index]
    return x, when, pd.read_csv(DATA / "ground_truth.csv", index_col=0).loc[x.index]


@pytest.fixture(scope="module")
def model(data):
    x, _, truth = data
    return FraudModel(n_estimators=80).fit(x, truth.is_fraud)


def test_models_only_see_the_facts(model):
    assert FEATURES == list(MEANING) and model.columns == FEATURES + ["anomaly_score"]
    assert not set(model.columns) & {"is_fraud", "fraud_type", "scenario", "case_id"}


def test_forest_never_sees_the_labels(data, model):
    x, _, truth = data
    shuffled = truth.is_fraud.sample(frac=1, random_state=1).to_numpy()
    other = FraudModel(n_estimators=5).fit(x, shuffled)
    assert np.array_equal(other.anomaly(x), model.anomaly(x))


def test_time_split_keeps_order_and_whole_cases(data):
    x, when, truth = data
    s = split_by_time(x, when, truth)
    assert when[s["train"]].max() < when[s["validate"]].min() <= when[s["validate"]].max() < when[s["test"]].min()
    cases = [set(truth.case_id[p].dropna()) for p in s.values()]
    assert cases[0] and not cases[0] & cases[1] and not cases[1] & cases[2] and not cases[0] & cases[2]


def test_worse_evidence_never_lowers_the_risk(data, model):
    x = data[0].dropna().head(200)
    base = model.booster.predict_proba(model.inputs(x))[:, 1]
    for fact, sign in DIRECTION.items():
        worse = model.inputs(x)                           # the anomaly score is kept as it was
        worse[fact] += sign * (1 if x[fact].max() <= 2 else 50)
        assert (model.booster.predict_proba(worse)[:, 1] >= base - 1e-6).all(), fact


def test_blank_facts_still_give_an_answer(model):
    p = model.probability(pd.DataFrame([{k: np.nan for k in MEANING} | {"amount": 5000.0}]))
    assert 0 <= p[0] <= 1


def test_saved_model_gives_the_same_answers(data, model, tmp_path):
    model.save(tmp_path, version="t")
    assert np.array_equal(load_model(tmp_path).probability(data[0]), model.probability(data[0]))
