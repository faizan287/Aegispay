import numpy as np
import pytest

from aegispay.baseline import MAX_MOVE, trusted_normal, usual_swing
from aegispay.features import build
from tests.test_features import world


def days(n, gap=10):
    return np.datetime64("2025-01-01T10:00") + np.arange(n) * np.timedelta64(gap, "D")


def test_needs_three_payments():
    assert np.isnan(trusted_normal(np.array([100.0, 100.0]), days(2))).all()
    assert trusted_normal(np.array([100.0, 90.0, 110.0]), days(3))[-1] == 100


def test_a_slow_rise_cannot_teach_the_system():
    """30,000 rising 12% every 10 days: the invoice triples, but trusted normal must lag far behind."""
    paid = 30000 * np.r_[np.ones(6), 1.12 ** np.arange(1, 11)]
    normal = trusted_normal(paid, days(16))
    assert paid[-1] / normal[-2] > 2
    assert normal[-1] <= 30000 * (1 + MAX_MOVE) ** (110 / 30)


def test_an_honest_growing_vendor_is_followed():
    paid = 30000 * (1 + 0.05) ** (np.arange(36) / 3)          # 5% a month for a year
    normal = trusted_normal(paid, days(36))
    assert (paid[6:] / normal[5:-1] < 1.15).all()


def test_flooding_with_payments_does_not_speed_up_learning():
    burst = days(6)[-1] + np.arange(1, 31) * np.timedelta64(1, "h")
    normal = trusted_normal(np.r_[np.full(6, 100.0), np.full(30, 200.0)], np.r_[days(6), burst])
    assert normal[-1] < 102


def test_one_extreme_or_refused_payment_teaches_nothing():
    paid, refused = np.r_[np.full(6, 100.0), 900.0, 100.0], np.zeros(8, bool)
    assert trusted_normal(paid, days(8))[-1] == 100
    paid = np.r_[np.full(6, 100.0), 200.0, 200.0, 200.0]
    refused = np.r_[np.zeros(6, bool), True, True, True]
    assert trusted_normal(paid, days(9))[-1] > 100 == trusted_normal(paid, days(9), refused)[-1]


@pytest.mark.parametrize("status, learns", [("RELEASED", True), ("HELD", False), ("BLOCKED", False), ("REJECTED", False)])
def test_refused_payments_in_the_tables_are_ignored(status, learns):
    t = world(amount=30000.0)
    t["invoices"] = t["invoices"].assign(status="RELEASED")
    t["invoices"].loc[2:4, ["amount", "status"]] = [60000.0, status]
    normal = 30000 / build(t).loc["x", "amount_vs_trusted"] if not np.isnan(build(t).loc["x", "amount_vs_trusted"]) else None
    assert (normal is not None and normal > 30000) == learns


def test_swing_is_wide_for_erratic_vendors_and_cannot_be_widened_by_a_slow_rise():
    rng = np.random.default_rng(1)
    steady, erratic = 100 * np.exp(rng.normal(0, .1, 60)), 100 * np.exp(rng.normal(0, 1, 60))
    assert usual_swing(erratic) == pytest.approx(.67, abs=.25) and usual_swing(steady) == pytest.approx(.067, abs=.025)
    rise = np.r_[steady, 100 * 1.12 ** np.arange(1, 11) * np.exp(rng.normal(0, .1, 10))]
    assert usual_swing(rise) < 1.5 * usual_swing(steady)
    assert np.isnan(usual_swing(np.array([1.0, 2.0])))


def test_an_erratic_vendor_is_not_accused_of_creeping_up():
    from aegispay.rules import run
    from tests.test_rules import CLEAN
    assert not run(CLEAN | dict(drift_vs_trusted=2.5, drift_vs_swing=1.2))
