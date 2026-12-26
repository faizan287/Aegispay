import numpy as np
import pandas as pd
import pytest

from aegispay.explain import SAY, explain, fraud_pushes, sentence, unusual_facts
from aegispay.features import MEANING
from aegispay.risk import assess


def test_every_fact_has_words_for_every_value():
    assert set(SAY) == set(MEANING)
    for fact in MEANING:
        for v in (0.0, 1.0, 2.0, 37.5, np.nan):
            text = sentence(fact, v)
            assert text and "nan" not in text.lower() and "_" not in text


def test_pushes_add_up_to_what_the_model_really_said(data, model):
    x = data[0].iloc[:300]
    push, base = fraud_pushes(model, x)
    log_odds = push.sum(axis=1) + base
    assert np.allclose(1 / (1 + np.exp(-log_odds)), model.probability(x), atol=1e-4)


def test_a_loyal_or_new_vendor_is_never_a_reason(data, model):
    """A longer history must not raise the fraud estimate, and the forest must not see vendor age at all."""
    x = data[0].dropna().head(100)
    more = x.assign(history_count=x.history_count + 40, vendor_age_days=x.vendor_age_days + 900)
    assert (model.probability(more) <= model.probability(x) + 1e-6).all()
    assert np.array_equal(model.anomaly(more), model.anomaly(x))


def explained(model, row):
    a = assess(row.iloc[0].to_dict(), float(model.probability(row)[0]), float(model.anomaly(row)[0]))
    return a, explain(row, model, a)


def test_evidence_and_model_opinion_stay_apart(data, model):
    x, _, truth = data
    for kind in ("bank_takeover", "dup_exact", "inflated_amount", "normal"):
        a, e = explained(model, x.loc[[truth.index[truth.scenario == kind][0]]])
        assert e["evidence"] == [f.reason for f in a.findings if not f.rule.startswith("model_")]
        assert not any("Resembles" in t for t in e["evidence"])
        assert all(r["push"] > 0 for r in e["fraud"]["raises"]) and all(r["push"] < 0 for r in e["fraud"]["lowers"])
        assert e["summary"].startswith({"APPROVE": "Approved", "HOLD": "Held", "BLOCK": "Blocked"}[a.decision])


def test_a_strange_amount_is_named_as_the_reason(data, model):
    row = data[0].dropna().iloc[[0]].copy()
    row[["amount_vs_recent", "amount_vs_old"]] = 40.0
    assert set(unusual_facts(model, row, top=2)) == {"amount_vs_recent", "amount_vs_old"}


def test_works_without_models(data):
    row = data[0].iloc[[0]]
    e = explain(row, None, assess(row.iloc[0].to_dict()))
    assert "fraud" not in e and "fraud model" in e["not_checked"]


def test_matches_the_official_shap_library(data, model):
    shap = pytest.importorskip("shap")
    x = data[0].iloc[:100]
    assert np.allclose(shap.TreeExplainer(model.booster).shap_values(model.inputs(x)), fraud_pushes(model, x)[0].to_numpy(), atol=1e-4)
