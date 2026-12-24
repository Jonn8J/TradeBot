"""Цели на закрытиях M15 и правила пересмотра открытой позиции."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from math import log, sqrt

import numpy as np

from models.hourly_forecast import cyclic_time
from research.backtest import Execution
from research.first_touch import LOOKBACK
from tradebot.candles import M15, MOSCOW, Candle, window_status
from tradebot.commission import BPS, INVESTOR_MAX_BPS, commission_rate

HOUR_BARS = 4
BUY_PROBABILITY = 0.50


@dataclass(frozen=True)
class CloseWindow:
    at: datetime
    features: tuple[tuple[float, ...], ...]
    next_bps: float | None
    hour_bps: tuple[float, ...]


def close_windows(bars: list[Candle], lookback=LOOKBACK):
    """Доступность входа проверяем по прошлым свечам, цели строим отдельно."""
    sessions = [bar.start.astimezone(MOSCOW).date() for bar in bars]
    features = [
        (*map(float, (bar.open, bar.high, bar.low, bar.close, bar.volume)), *cyclic_time(bar))
        for bar in bars
    ]
    for index in range(lookback - 1, len(bars)):
        current = bars[index]
        first = index - lookback + 1
        if window_status(bars, index, lookback) != "ready":
            continue
        targets = []
        for step, future in enumerate(bars[index + 1:index + 1 + HOUR_BARS], 1):
            if future.start - current.start != step * M15 or sessions[index + step] != sessions[index]:
                break
            targets.append(float(BPS * (future.close / current.close - 1)))
        yield CloseWindow(
            current.start + M15, tuple(features[first:index + 1]),
            targets[0] if targets else None,
            tuple(targets) if len(targets) == HOUR_BARS else (),
        )


def target_rows(windows: list[CloseWindow], bounds, horizon: int):
    """Исключаем окна, чья будущая цель пересекает границу выборки."""
    start, stop = bounds
    return [
        index for index, row in enumerate(windows)
        if start <= row.at - M15 < stop and row.at + horizon * M15 <= stop
        and (bool(row.hour_bps) if horizon == HOUR_BARS else row.next_bps is not None)
    ]


def cost_factors(rules: Execution) -> tuple[Decimal, Decimal]:
    rate = commission_rate(INVESTOR_MAX_BPS if rules.commission_bps is None else rules.commission_bps)
    slip = rules.slippage_bps / BPS
    return (1 + slip) * (1 + rate), (1 - slip) * (1 - rate)


def is_entry_time(at: datetime) -> bool:
    return time(10) <= at.astimezone(MOSCOW).time() <= time(17)


def buy_threshold(probabilities, acceptance: float | None) -> float:
    if acceptance is None:
        return BUY_PROBABILITY
    if not len(probabilities):
        raise ValueError("На валидации нет прогнозов в часы входа.")
    return float(np.sort(probabilities)[-int(np.ceil(len(probabilities) * acceptance))])


@dataclass(frozen=True)
class DecisionForecast:
    p_buy: float
    next_net_bps: float
    hour_end_bps: float
    hour_min_bps: float


def decide(forecast: DecisionForecast, *, invested: bool, entry_allowed: bool,
           buffer_bps: float, consider_hour: bool, entry_threshold: float = BUY_PROBABILITY) -> bool | None:
    if not invested:
        return True if entry_allowed and forecast.p_buy >= entry_threshold else None
    if forecast.next_net_bps >= -buffer_bps:
        return None
    # Часовой прогноз может отложить только продажу при небольшом снижении.
    recovery = (
        forecast.next_net_bps >= -buffer_bps - 10
        and forecast.hour_end_bps > 0
        and forecast.hour_min_bps >= -30
    )
    return None if consider_hour and recovery else False


def mean_absolute_error(actual, prediction) -> float:
    return float(np.mean(np.abs(actual - prediction)))


def realized_volatility_before(bars: list[Candle]) -> dict[datetime, float]:
    """Четыре доходности M15 до сигнальной свечи, без перерывов и смены даты."""
    past = deque(maxlen=HOUR_BARS)
    result = {}
    previous = None
    for bar in bars:
        if (previous is None or bar.start - previous.start != M15
                or bar.start.astimezone(MOSCOW).date() != previous.start.astimezone(MOSCOW).date()):
            past.clear()
        else:
            if len(past) == HOUR_BARS:
                result[bar.start + M15] = float(BPS) * sqrt(sum(past))
            past.append(log(float(bar.close / previous.close)) ** 2)
        previous = bar
    return result


def trailing_policy(prices: dict[datetime, Decimal], buys: set[datetime],
                    trail_bps: int | dict[datetime, Decimal]):
    """Выход по отступлению от максимального закрытия, наблюдавшегося после BUY."""
    peak = Decimal(0)
    stop = None
    fixed_width = Decimal(trail_bps) if isinstance(trail_bps, int) else None

    def decide_at(at: datetime, invested: bool) -> bool | None:
        nonlocal peak, stop
        close = prices[at]
        width = trail_bps.get(at) if isinstance(trail_bps, dict) else fixed_width
        if not invested:
            if at not in buys:
                return None
            if width is None:
                raise ValueError(f"{at}: входу не хватает прошлой волатильности.")
            peak = close
            stop = peak * (1 - width / BPS)
            return True
        peak = max(peak, close)
        if width is not None:
            proposed = peak * (1 - width / BPS)
            stop = proposed if stop is None else max(stop, proposed)
        return False if stop is not None and close <= stop else None

    return decide_at
