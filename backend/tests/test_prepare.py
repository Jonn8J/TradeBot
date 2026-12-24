"""Проверка изоляции временных выборок и доступности целей."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pytest

from datasets.features import FeatureConfig
from datasets.prepare import Plan, prepare
from datasets.sber_m15 import Study
from launchers.prepare import DEFAULT, read_plan
from tradebot.candles import M15, Candle

STUDY = Study("SBER", ("2026-01-01", "2026-02-01", "2026-03-01", "2026-05-01"))


def history():
    result = []
    for month in range(1, 5):
        day = datetime(2026, month, 1, 7, tzinfo=UTC)
        for i in range(50):
            p = Decimal(100 * month + i)
            result.append(Candle(day + i * M15, p, p + 1, p - 1, p, Decimal(1000)))
    return result


def test_forward_isolated():
    plan = Plan(STUDY, FeatureConfig(scaling="standard", sma=20), step_months=1)
    bars = history()
    a, b = prepare(plan, bars)
    assert a.dates[-1] == b.dates[2] == "2026-04-01"
    assert b.dates[:2] == ("2026-01-01", "2026-03-01")
    assert a.scaler != b.scaler
    assert list(replace(plan, rolling=True).periods())[1][0] == "2026-02-01"
    assert a.samples["train"].x.shape[:2] == (24, 8)
    for part in a.samples.values():
        assert np.isnan(part.next_bps[-1])
        assert np.isnan(part.hour_bps[-4:]).all()
        assert len(part.eligible[4]) == len(part.x) - 4
        assert len(part.eligible[1]) == len(part.x) - 1
    bars[55] = replace(bars[55], volume=Decimal(999999))
    changed = next(prepare(plan, bars))
    assert changed.scaler == a.scaler
    np.testing.assert_array_equal(changed.samples["train"].x, a.samples["train"].x)
    with pytest.raises(ValueError):
        replace(plan, warmup=25)


def test_gap_and_declared_pause():
    bars = history()
    del bars[65]
    plan = Plan(STUDY, FeatureConfig(sma=10))
    sample = next(prepare(plan, bars)).samples["validation"]
    assert sample.counts["gap"] == 7
    assert sample.counts["indicator_gap"] == 9
    assert np.isnan(sample.next_bps[7])
    marked = replace(plan, breaks=(bars[65].start.isoformat(),))
    counts = next(prepare(marked, bars)).samples["validation"].counts
    assert counts["break"] == 7 and "indicator_gap" not in counts


def test_b00_configs():
    assert read_plan(DEFAULT) == Plan(Study())
    example = read_plan(DEFAULT.with_name("m15_walk_forward.yaml"))
    assert len(list(example.periods())) == 3
    assert example.features.warmup(example.lookback) == 26


def test_missing_prehistory_and_late_data():
    plan = Plan(
        STUDY, FeatureConfig(sma=20, scaling="minmax"), warmup=29, step_months=1
    )
    bars = history()
    first = next(prepare(plan, bars))
    assert first.samples["train"].decisions[0] == bars[29].start + M15
    # Последний месяц не должен даже попадать в отпечаток первого шага.
    bars[-1] = replace(bars[-1], high=Decimal(5000))
    again = next(prepare(plan, bars))
    assert again.history_hash == first.history_hash
    for name in first.samples:
        np.testing.assert_array_equal(again.samples[name].x, first.samples[name].x)
