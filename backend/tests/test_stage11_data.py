"""Контракт между подготовкой, обучением и прогнозом M15."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pytest

from datasets.features import FeatureConfig
from datasets.prepare import (
    Plan,
    load_period,
    prediction_samples,
    prepare_fold,
    training_fold,
)
from datasets.sber_m15 import Study, bounds
from datasets.targets import labels, target_spec
from research.report import data_hash
from tradebot.candles import M15, MOSCOW, Candle

STUDY = Study("SBER", ("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01"))
START, VALID, TEST, STOP = bounds(*STUDY.dates)
PLAN = Plan(STUDY, FeatureConfig(scaling="standard", sma=10, atr=3, rsi=4))


@pytest.fixture
def history():
    bars = []
    for month in range(1, 5):
        begin = datetime(2026, month, 1, 7, tzinfo=UTC)
        for i in range(32):
            p = Decimal(month * 100 + i)
            bars.append(Candle(begin + i * M15, p, p + 1, p - 1, p, Decimal(10)))
    return bars


def test_training_excludes_test_and_keeps_warmup(history):
    full = prepare_fold(PLAN, history, STUDY.dates)
    train = training_fold(PLAN, history, STUDY.dates)
    assert set(train.samples) == {"train", "validation"}
    # 16 баров прогрева, 32 обучения и 32 валидации.
    assert train.history_hash == data_hash(history[16:96])
    assert train.scaler == full.scaler
    for name, part in train.samples.items():
        expected = full.samples[name]
        assert part.eligible == expected.eligible
        assert part.decisions == expected.decisions
        np.testing.assert_array_equal(part.x, expected.x)
        np.testing.assert_array_equal(part.hour_bps, expected.hour_bps)
        np.testing.assert_array_equal(part.next_bps, expected.next_bps)

    history[96] = replace(history[96], high=Decimal(9000))
    changed = training_fold(PLAN, history, STUDY.dates)
    assert train.history_hash == changed.history_hash
    assert train.scaler == changed.scaler
    assert train.issues == changed.issues


def test_prediction_without_labels_or_refit(history, monkeypatch):
    full = prepare_fold(PLAN, history, STUDY.dates)
    reference = full.samples["test"]
    scaler = json.loads(json.dumps(full.scaler))
    monkeypatch.setattr(
        "datasets.prepare.fit_scaler", lambda *args: pytest.fail("refit")
    )
    prefix = history[:104]  # 8 свечей проверки, ещё ни одного будущего закрытия
    partial = prediction_samples(PLAN, prefix, TEST, STOP, scaler)
    assert partial.decisions == reference.decisions[:1]
    np.testing.assert_array_equal(partial.x, reference.x[:1])
    assert partial.eligible == {1: [], 4: []}
    for name in ("p_buy", "next_bps"):
        assert labels(partial, name, 17).shape == (0,)

    history.pop(104)  # разрыв сразу после первого прогноза
    later = prediction_samples(PLAN, history, TEST, STOP, scaler)
    assert later.decisions[:1] == partial.decisions
    np.testing.assert_array_equal(later.x[:1], partial.x)
    assert 0 not in later.eligible[1] and 0 not in later.eligible[4]
    assert later.counts["indicator_gap"] == 9


def test_labels_apply_masks_before_strict_threshold(history):
    scaler = training_fold(PLAN, history[:96], STUDY.dates).scaler
    sample = prediction_samples(PLAN, history, TEST, history[108].start, scaler)
    assert sample.eligible == {1: [0, 1, 2, 3], 4: [0]}
    sample.hour_bps[0] = [1, 17, -10, 4]
    np.testing.assert_array_equal(labels(sample, "p_buy", 17), [0])
    np.testing.assert_array_equal(labels(sample, "p_buy", 16), [1])
    actual = labels(sample, "next_bps", 17)
    assert actual.dtype == np.float32
    np.testing.assert_allclose(actual, 10000 / np.arange(407, 411))
    sample.hour_bps[0, 1] = np.nan
    with pytest.raises(ValueError, match="p_buy"):
        labels(sample, "p_buy", 17)


def test_target_semantics():
    spec = target_spec("p_buy", 17)
    assert spec == json.loads(json.dumps(spec, allow_nan=False))
    assert spec["horizon"] == 4 and spec["roundtrip_bps"] == 17
    assert target_spec("next_bps", 17)["horizon"] == 1
    assert target_spec("next_bps", 17) == target_spec("next_bps", 99)
    with pytest.raises(ValueError):
        target_spec("p_buy", np.nan)
    with pytest.raises(ValueError):
        target_spec("buy", 17)


def test_prediction_checks_saved_feature_order_and_scale(history):
    scaler = training_fold(PLAN, history, STUDY.dates).scaler
    for change in (
        {"names": scaler["names"][::-1]},
        {"scaling": "none"},
        {"scale": [0] * len(scaler["scale"])},
    ):
        with pytest.raises(ValueError):
            prediction_samples(PLAN, history, TEST, STOP, scaler | change)


def test_csv_and_database_period_include_only_needed_history(
    history, tmp_path, monkeypatch
):
    path = tmp_path / "SBER_M15.csv"
    path.write_text(
        "start_msk,open,high,low,close,volume\n"
        + "".join(
            f"{b.start.astimezone(MOSCOW).isoformat()},{b.open},{b.high},{b.low},{b.close},{b.volume}\n"
            for b in history
        ),
        encoding="utf-8",
    )
    expected = history[16:96]
    assert load_period(PLAN, path, START, TEST) == expected

    def database(begin, stop, symbol, *, previous):
        assert (begin, stop, symbol, previous) == (START, TEST, STUDY.symbol, 16)
        return expected

    monkeypatch.setattr("datasets.prepare.database_bars", database)
    assert load_period(PLAN, None, START, TEST) == expected
    with pytest.raises(ValueError, match="UTC"):
        load_period(PLAN, path, START.replace(tzinfo=None), TEST)
