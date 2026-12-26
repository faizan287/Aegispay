import copy

import pytest

from aegispay.features import MEANING
from aegispay.replay import replay, with_limit
from aegispay.risk import POLICY
from aegispay.whatif import CHECKS, DOUBT, relevant, simulate
from tests.test_risk import DUPLICATE, TAKEOVER
from tests.test_rules import CLEAN

SAFE = {"safe": True}


def test_original_is_never_changed(model):
    facts, before_policy = CLEAN | TAKEOVER, dict(POLICY)
    kept = copy.deepcopy(facts)
    simulate(facts, model, ["bank_confirmed"], {"hold_from": 20}, safe_contact=SAFE)
    assert facts == kept and POLICY == before_policy


@pytest.mark.parametrize("facts, check", [
    (TAKEOVER, "bank_confirmed"), (DUPLICATE, "not_a_duplicate"), (dict(po_over_pct=40, po_total_over_pct=40), "order_corrected"),
    (dict(split_suspect=1), "split_approved"), (dict(amount_vs_recent=8), "amount_confirmed"), (dict(history_count=0, vendor_kyc=0), "identity_confirmed")])
def test_each_check_settles_its_own_problem(facts, check):
    f = CLEAN | facts
    assert relevant(f) == [check]
    before, after, diff = simulate(f, checks=[check], safe_contact=SAFE)
    assert before["decision"] != "APPROVE" and after["decision"] == "APPROVE" and diff["settled"] and not diff["new"]


def test_settling_one_problem_leaves_the_other():
    _, after, _ = simulate(CLEAN | TAKEOVER | dict(po_over_pct=40), checks=["bank_confirmed"], safe_contact=SAFE)
    assert after["decision"] == "HOLD"


@pytest.mark.parametrize("contact", [None, {}, {"safe": False}])
def test_bank_cannot_be_confirmed_through_an_unsafe_contact(contact):
    with pytest.raises(ValueError, match="safe contact"):
        simulate(CLEAN | TAKEOVER, checks=["bank_confirmed"], safe_contact=contact)


def test_no_simulation_teaches_people_to_change_the_payment():
    changed = {fact for _, new, _ in CHECKS.values() for fact in new}
    assert changed <= set(MEANING) and set(CHECKS) == set(DOUBT)
    assert not changed & {"amount", "odd_hour", "weekend", "payments_last_7d", "history_count", "split_total_vs_limit"}


def test_a_passed_check_never_raises_the_score(data, model):
    for row in data[0].iloc[::60].to_dict("records"):
        for check in relevant(row):
            before, after, _ = simulate(row, model, [check], safe_contact=SAFE)
            assert after["score"] <= before["score"], (check, row)


def test_policy_what_if_and_bad_input():
    facts = CLEAN | dict(po_over_pct=8)
    assert simulate(facts, policy={"po_tolerance_pct": 10})[1]["decision"] == "APPROVE"
    for bad in (dict(checks=["lower_amount"]), dict(policy={"nonsense": 1}), dict(policy={"approval_limit": 5})):
        with pytest.raises(ValueError):
            simulate(facts, **bad)
    halved = facts | dict(split_suspect=1)
    assert any("each under the approval limit" in r for r in simulate(facts, policy={"approval_limit": 50000}, limit_facts=halved)[2]["new"])


def test_replay_counts_and_same_policy_changes_nothing(data, model):
    x, _, truth = data
    same = replay(x, model, {}, is_fraud=truth.is_fraud)
    assert same["old"] == same["new"] and not same["stricter"] and not same["looser"]
    r = replay(x, model, {"hold_from": 15}, is_fraud=truth.is_fraud)
    assert r["new"]["approved"] < r["old"]["approved"] and not r["looser"]
    n = r["new"]
    assert n["approved"] + n["held"] + n["blocked"] == len(x)
    assert n["fraud_stopped"] + n["honest_delayed"] == n["held"] + n["blocked"]
    assert "fraud_stopped" not in replay(x, None, {"hold_from": 15})["new"]     # unknown outcomes are not invented


def test_replaying_a_limit_equals_rebuilding_everything(data):
    from tests.conftest import DATA
    from aegispay.features import build, load
    t, x = load(DATA), data[0]
    vendors = list(t["vendors"].vendor_id.iloc[::25])
    full = build(t, approval_limit=60_000, vendors=vendors)
    quick = with_limit(x.loc[x.index.intersection(full.index)], t, 60_000)
    assert len(quick) > 500
    import pandas as pd
    pd.testing.assert_frame_equal(quick, full.loc[quick.index])
