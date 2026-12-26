import numpy as np
import pytest

from aegispay.features import MEANING
from aegispay.rules import MAX_POINTS, TOPICS, not_checked, run, summary

CLEAN = {k: 0.0 for k in MEANING} | dict(amount=30000, amount_vs_recent=1, amount_vs_old=1, amount_vs_trusted=1, drift_vs_trusted=1, drift_vs_swing=0, paid_vs_invoiced=1, history_count=20,
    vendor_age_days=900, vendor_kyc=1, frequency_vs_normal=1, has_po=1, split_total_vs_limit=.3, split_count=1, bank_age_days=900, trusted_channels=2)


def result(**facts):
    found = run(CLEAN | facts)
    return [x.rule for x in found], summary(found)[1]


def test_a_clean_payment_has_no_findings():
    assert run(CLEAN) == [] and summary([]) == (0, None) and not_checked(CLEAN) == []


@pytest.mark.parametrize("facts, rule, minimum", [
    (dict(dup_exact=1, dup_same_bill=1, po_total_over_pct=100), "duplicate_exact", "BLOCK"),
    (dict(dup_similar=1, dup_same_bill=1), "duplicate_edited", "HOLD"),
    (dict(dup_same_bill=1), "duplicate_renumbered", "HOLD"),
    (dict(dup_exact=1), "duplicate_number", "HOLD"),
    (dict(dup_similar=1), "similar_number", None),
    (dict(po_wrong_vendor=1), "po_wrong_vendor", "HOLD"),
    (dict(po_over_pct=20), "po_mismatch", "HOLD"),
    (dict(po_total_over_pct=20), "po_overbilled", "HOLD"),
    (dict(has_po=0), "no_po", None),
    (dict(split_suspect=1), "invoice_split", "HOLD"),
    (dict(bank_unknown=1, bank_age_days=np.nan), "bank_unknown", "HOLD"),
    (dict(bank_shared=1), "bank_shared", "HOLD"),
    (dict(bank_changed=1, bank_unverified=1, contact_changed_near_bank=1), "bank_takeover_pattern", "HOLD"),
    (dict(bank_changed=1, bank_unverified=1), "bank_changed_unverified", "HOLD"),
    (dict(bank_changed=1, contact_changed_near_bank=1, bank_age_days=5), "bank_changed_with_contact", "HOLD"),
    (dict(bank_unverified=1), "bank_never_verified", None),
    (dict(amount_vs_recent=8), "amount_very_high", "HOLD"),
    (dict(amount_vs_recent=4), "amount_high", None),
    (dict(drift_vs_trusted=2, drift_vs_swing=5), "slow_rise", "HOLD"),
    (dict(paid_vs_invoiced=1.2), "paid_more_than_billed", "HOLD"),
    (dict(frequency_vs_normal=5, payments_last_7d=5), "busy_week", None),
    (dict(odd_hour=1), "odd_hour", None),
    (dict(history_count=0, vendor_kyc=0), "new_vendor_unverified", "HOLD"),
    (dict(history_count=0, vendor_age_days=10, amount=80000), "new_vendor_large", "HOLD"),
])
def test_each_rule_fires_alone_with_its_minimum(facts, rule, minimum):
    assert result(**facts) == ([rule], minimum)


@pytest.mark.parametrize("facts", [
    dict(po_over_pct=3),                                             # freight or rounding
    dict(po_over_pct=-60, po_total_over_pct=-20),                    # part-delivery
    dict(bank_changed=1, bank_age_days=200),                         # an old, verified change
    dict(history_count=0, vendor_age_days=5, amount_vs_recent=np.nan, amount_vs_old=np.nan),   # new, small, verified
])
def test_honest_situations_stay_silent(facts):
    assert result(**facts) == ([], None)


def test_missing_data_is_reported_not_passed():
    blank = {k: np.nan for k in MEANING}
    assert run(blank) == [] and not_checked(blank) == list(TOPICS)


def test_policy_can_be_changed_without_touching_the_original():
    facts = CLEAN | dict(po_over_pct=8)
    assert run(facts) and not run(facts, {"po_tolerance_pct": 10}) and run(facts)


def test_points_are_capped_and_the_strictest_minimum_wins():
    found = run(CLEAN | dict(dup_exact=1, dup_same_bill=1, bank_unknown=1, amount_vs_recent=9))
    assert summary(found) == (MAX_POINTS, "BLOCK") and found[0].minimum == "BLOCK"
