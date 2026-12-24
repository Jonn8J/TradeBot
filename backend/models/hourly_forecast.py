"""Подготовка признаков и действия для базового часового прогноза по M15."""

from bisect import bisect_left
from datetime import time, timedelta
from math import cos, log1p, sin, tau

import numpy as np

from models.signals import Signal
from tradebot.candles import M5, M15, MOSCOW, Candle, fifteen_minute_bars

# Порядок имён совпадает с порядком значений в features_for.
FEATURE_NAMES = ("body_bps", "range_bps", "log_volume", "time_sin", "time_cos")
LOOKBACK = 8  # Число закрытых M15 во входном окне, здесь это два часа.
HORIZON_MINUTES = 60  # Горизонт часового прогноза в минутах.


def cyclic_time(bar: Candle) -> tuple[float, float]:
    """Синус и косинус времени закрытия M15 по Москве."""
    closed = (bar.start + M15).astimezone(MOSCOW)
    angle = tau * (closed.hour * 60 + closed.minute) / 1440
    return sin(angle), cos(angle)


def features_for(bar: Candle) -> tuple[float, ...]:
    """Преобразовать одну закрытую M15 в пять чисел в порядке FEATURE_NAMES."""
    return (
        float(10_000 * (bar.close / bar.open - 1)),  # Изменение от открытия к закрытию.
        float(10_000 * (bar.high - bar.low) / bar.open),  # Диапазон в б.п. от открытия.
        log1p(float(bar.volume)),  # log(1 + объём) сглаживает крупные всплески.
        *cyclic_time(bar),
    )


def feature_windows(m15: list[Candle], lookback: int):
    """Собрать последовательность признаков и время закрытия её последней свечи."""
    features = [features_for(bar) for bar in m15]
    for index in range(lookback - 1, len(m15)):
        first = index - lookback + 1
        left, right = m15[first].start, m15[index].start
        # На сетке M15 такая длина окна означает, что все свечи идут подряд.
        if right - left == (lookback - 1) * M15:
            yield index, left, right + M15, tuple(features[first : index + 1])


def forecast_signals(bars, predict, *, lookback, horizon_minutes, interval=M5):
    """Превратить прогноз доходности в сигналы для симулятора."""
    m15 = bars if interval == M15 else fifteen_minute_bars(bars)[0]
    starts = [bar.start for bar in bars]
    opens = set(starts)
    execution_times = [at + M15 for at in starts] if interval == M15 else starts
    times, inputs = [], []
    for _, first, at, window in feature_windows(m15, lookback):
        local = at.astimezone(MOSCOW)
        if (
            first.astimezone(MOSCOW).date() == local.date()
            and time(10) <= local.time() <= time(17)
            and (interval == M15 or at in opens)
        ):
            times.append(at)
            inputs.append(window)
    if not times:
        return
    predictions = predict(np.asarray(inputs, dtype=np.float32))
    if not np.isfinite(predictions).all():
        raise ValueError("Модель вернула неконечные прогнозы.")
    # Вход при положительном прогнозе и выход через час задаёт симуляция.
    available_after = None
    for at, prediction in zip(times, predictions, strict=True):
        if prediction <= 0 or (available_after is not None and at <= available_after):
            continue
        exit_at = at + timedelta(minutes=horizon_minutes)
        yield Signal(at, True)
        yield Signal(exit_at, False)
        exit_index = bisect_left(execution_times, exit_at)
        if exit_index == len(execution_times):
            break
        available_after = execution_times[exit_index]
