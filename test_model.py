"""Regression tests for flow, metrics and basin-wide water accounting."""
import numpy as np
import pytest
from run import DATA, TRAIN, forward, read_event, xaj


@pytest.mark.parametrize("name", (*TRAIN, "event4"))
def test_water_balance(name):
    q, ledger = forward(read_event(name), xaj.load_params(DATA / "params_initial.csv"))
    assert len(q) == 40 and np.all(q >= 0)
    assert np.max(np.abs(ledger[:, -1])) < 1e-8
    assert abs(ledger[:, -1].sum()) < 1e-8


def test_zero_input_empty_basin():
    df, state = read_event("event1")
    df.loc[:, ["面雨量P(mm)", "蒸发皿EM(mm)"]] = 0.
    q, ledger = forward((df, dict.fromkeys(state, 0.)), xaj.load_params(DATA / "params_initial.csv"))
    np.testing.assert_allclose(q, 0.)
    np.testing.assert_allclose(ledger, 0.)


def test_metrics_and_conversion():
    assert xaj.dc_coefficient([0, 2], [0, 2]) == 1
    assert xaj.dc_coefficient([0, 2], [1, 1]) == 0
    assert xaj.rmse([0, 2], [1, 1]) == 1
    assert xaj.U_CONV * 6 * 3600 == pytest.approx(2e6)


def test_constant_channel_inflow():
    q = np.full(40, 120.)
    np.testing.assert_allclose(xaj.muskingum(q, 12., .2), q)

