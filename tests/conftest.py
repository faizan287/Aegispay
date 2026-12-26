"""Slow setup shared by all tests: one fifth of the vendors and one small trained model."""
from pathlib import Path

import pandas as pd
import pytest

from aegispay.features import build, load
from aegispay.models import FraudModel

DATA = Path(__file__).parents[1] / "data/generated"


@pytest.fixture(scope="session")
def data():
    t = load(DATA)
    x = build(t, vendors=list(t["vendors"].vendor_id.iloc[::5]))
    when = t["payments"].set_index("payment_id").requested_at.loc[x.index]
    return x, when, pd.read_csv(DATA / "ground_truth.csv", index_col=0).loc[x.index]


@pytest.fixture(scope="session")
def model(data):
    x, _, truth = data
    return FraudModel(n_estimators=80).fit(x, truth.is_fraud)
