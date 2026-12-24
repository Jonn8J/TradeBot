"""Общие признаки и метки для сравнения моделей на закрытых M15."""

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from models.hourly_forecast import feature_windows
from tradebot.candles import M5, MOSCOW, Candle, fifteen_minute_bars


@dataclass(frozen=True)
class ForecastSample:
    """Входное окно и известный из истории результат через час."""

    signal_at: datetime
    exit_at: datetime
    features: tuple[tuple[float, ...], ...]
    previous_bps: float
    future_bps: float


def make_samples(m5: list[Candle], lookback: int) -> list[ForecastSample]:
    if lookback < 5:
        raise ValueError("Для сравнения с предыдущим часом нужно хотя бы пять M15.")
    # Входные признаки берём из собранных M15, цены для цели берём из M5.
    m15, _ = fifteen_minute_bars(m5)
    execution = {bar.start: index for index, bar in enumerate(m5)}
    samples = []
    for index, first, signal_at, features in feature_windows(m15, lookback):
        exit_at = signal_at + 12 * M5
        if first.astimezone(MOSCOW).date() != exit_at.astimezone(MOSCOW).date():
            continue
        entry = execution.get(signal_at)
        exit_index = execution.get(exit_at)
        # Для измерения доходности нужны доступные цены открытия и полное окно.
        if entry is None or exit_index is None or exit_index - entry != 12:
            continue
        # Предыдущий час нужен для отдельной оценки разворотов.
        past = m15[index].close / m15[index - 4].close - 1
        # Цель в момент сигнала берёт открытие M5 и сравнивает его с открытием через час.
        future = m5[exit_index].open / m5[entry].open - 1
        samples.append(
            ForecastSample(
                signal_at,
                exit_at,
                features,
                float(10_000 * past),
                float(10_000 * future),
            )
        )
    return samples


def split_samples(
    samples: list[ForecastSample], validation_start: datetime, validation_end: datetime
) -> tuple[list[ForecastSample], list[ForecastSample]]:
    # Обучающая метка целиком заканчивается до начала валидации.
    train = [sample for sample in samples if sample.exit_at < validation_start]
    validation = [
        sample
        for sample in samples
        if sample.signal_at >= validation_start and sample.exit_at < validation_end
    ]
    return train, validation


def to_arrays(samples: list[ForecastSample]) -> tuple[np.ndarray, np.ndarray]:
    """Вернуть X формы (примеры, свечи, признаки) и одно число y на пример."""
    return (
        np.asarray([sample.features for sample in samples], dtype=np.float32),
        np.asarray([sample.future_bps for sample in samples], dtype=np.float32),
    )


def reversal(previous: np.ndarray, forward: np.ndarray, threshold: float) -> np.ndarray:
    return ((previous >= threshold) & (forward <= -threshold)) | (
        (previous <= -threshold) & (forward >= threshold)
    )
