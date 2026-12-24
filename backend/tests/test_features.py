"""Проверка чисел, границ прогрева и изоляции будущих данных."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pytest

from datasets.features import FeatureConfig, build_features, fit_scaler, transform
from research.rolling_exit import close_windows
from tradebot.candles import M15, Candle


def bars(prices):
    start = datetime(2026, 1, 15, 7, tzinfo=UTC)
    return [
        Candle(start + i * M15, price, price + 1, price - 1, price, Decimal(99))
        for i, price in enumerate(map(Decimal, prices))
    ]


def test_default_matches_control_windows():
    config = FeatureConfig()
    history = bars(range(100, 115))
    raw = build_features(history, config)
    assert config.names == (
        "open",
        "high",
        "low",
        "close",
        "volume",
        "time_sin",
        "time_cos",
    )
    for start, row in enumerate(close_windows(history)):
        np.testing.assert_array_equal(raw[start : start + 8], row.features)
    np.testing.assert_array_equal(transform(raw, fit_scaler(raw, [0, 1], config)), raw)


def test_simple_indicators_and_manual_warmup():
    config = FeatureConfig(sma=2, rsi=2, atr=2, log_volume=True, cyclic=False)
    assert config.warmup(8) == 9
    assert FeatureConfig(sma=20).warmup(8) == 26
    assert config.warmup(8, manual=30) == 30
    with pytest.raises(ValueError, match="минимум 9"):
        config.warmup(8, manual=8)
    raw = build_features(bars([100, 104, 102, 102, 102, 106]), config)
    np.testing.assert_allclose(raw[:, 4], np.log(100))
    np.testing.assert_allclose(raw[:, 5], [np.nan, 102, 103, 102, 102, 104])
    np.testing.assert_allclose(raw[:, 6], [np.nan, np.nan, 100 * 4 / 6, 0, 50, 100])
    np.testing.assert_allclose(raw[:, 7], [np.nan, np.nan, 4, 2.5, 2, 3.5])
    with pytest.raises(ValueError, match="незрелые"):
        fit_scaler(raw, [0, 1], config)


@pytest.mark.parametrize("scale", ["standard", "minmax"])
def test_future_price_cannot_change_training_or_scaler(scale):
    config = FeatureConfig(sma=2, rsi=3, atr=3, scaling=scale)
    observed = [100, 102, 103, 101, 103, 108]
    a = build_features(bars(observed + [110]), config)
    b = build_features(bars(observed + [8000]), config)
    np.testing.assert_array_equal(a[:-1], b[:-1])
    state = fit_scaler(a, [3, 4, 5, 4, 4], config)
    assert state == fit_scaler(b, [3, 4, 5], config)
    assert state["rows"] == 3
    x = transform(b, json.loads(json.dumps(state, allow_nan=False)))
    np.testing.assert_array_equal(x[:, -2:], b[:, -2:])
    np.testing.assert_array_equal(x[:, 4], 0)
    assert x[-1, 0] > 1
    if scale == "standard":
        assert x[3:6, 0].std() == pytest.approx(1)
        assert x[3:6, 0].mean() == pytest.approx(0)
    else:
        np.testing.assert_allclose(x[3:6, 0], [0, 2 / 7, 1])


def test_insufficient_history_and_invalid_indices():
    config = FeatureConfig(rsi=14, sma=30, atr=10, cyclic=False)
    raw = build_features(bars([100]), config)
    assert np.isnan(raw[:, 5:]).all()
    for indices in ([], [-1], [1], [0.2], [False]):
        with pytest.raises(ValueError):
            fit_scaler(raw, indices, config)
    with pytest.raises(ValueError):
        FeatureConfig(sma=0)
    with pytest.raises(ValueError):
        FeatureConfig(atr=True)
