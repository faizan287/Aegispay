import numpy as np
import pytest

from aegispay.risk import assess
from tests.test_rules import CLEAN

DUPLICATE = dict(dup_exact=1, dup_same_bill=1)
TAKEOVER = dict(bank_changed=1, bank_unverified=1, contact_changed_near_bank=1)


def a(facts=None, prob=0.0, odd=0.0, **policy):
    return assess(CLEAN | (facts or {}), prob, odd, policy)


def test_clean_payment_is_approved_with_zero():
    r = a()
    assert (r.score, r.decision, r.findings, r.not_checked, r.low_confidence) == (0, "APPROVE", [], [], False)


def test_score_is_the_sum_of_its_parts():
    r = a(dict(bank_changed=1, bank_unverified=1), prob=.5, odd=95)
    assert (r.rule_points, r.fraud_points, r.unusual_points, r.score, r.decision, r.lifted) == (35, 15, 5, 55, "HOLD", False)


def test_exact_duplicate_is_blocked_even_if_both_models_like_it():
    r = a(DUPLICATE)
    assert (r.score, r.decision, r.lifted) == (71, "BLOCK", True)


def test_a_minimum_hold_lifts_a_low_score():
    r = a(dict(po_over_pct=10))
    assert (r.rule_points, r.score, r.decision, r.lifted) == (20, 30, "HOLD", True)


def test_models_alone_can_hold_but_never_block():
    r = a(prob=1.0, odd=100)
    assert r.score == 40 and r.decision == "HOLD"
    assert a(prob=.35).decision == "HOLD" and a(odd=99.2).decision == "HOLD" and a(prob=.2, odd=95).decision == "APPROVE"


def test_strong_evidence_from_both_sides_blocks():
    assert a(TAKEOVER, prob=.9).decision == "BLOCK" and a(TAKEOVER).decision == "HOLD"


@pytest.mark.parametrize("prob", [0, .3, .7, 1])
@pytest.mark.parametrize("facts", [{}, DUPLICATE, TAKEOVER, dict(po_over_pct=30, amount_vs_recent=9), dict(has_po=0, odd_hour=1)])
def test_score_and_decision_always_agree(facts, prob):
    r = a(facts, prob, 97)
    assert 0 <= r.score <= 100
    assert r.decision == ("APPROVE" if r.score < 30 else "HOLD" if r.score <= 70 else "BLOCK")


def test_changed_thresholds_keep_the_minimums():
    r = a(DUPLICATE, hold_from=20, block_above=90)
    assert r.decision == "BLOCK" and r.score == 91
    with pytest.raises(ValueError):
        a(hold_from=80, block_above=70)


def test_missing_models_and_missing_history_are_admitted():
    r = assess(CLEAN | dict(history_count=0, vendor_age_days=5, amount_vs_recent=np.nan))
    assert r.low_confidence and r.decision == "APPROVE"
    assert r.not_checked == ["unusual amount", "fraud model", "unusual-payment model"]
