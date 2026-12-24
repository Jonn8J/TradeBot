"""Разметка первого касания и выходы на готовых свечах M15."""

from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from enum import IntEnum

from models.hourly_forecast import cyclic_time
from tradebot.candles import M15, M15_LOOKBACK, MOSCOW, Candle

FEATURES = ("open", "high", "low", "close", "volume", "time_sin", "time_cos")
LOOKBACK = M15_LOOKBACK


class Outcome(IntEnum):
    LOWER = 0
    NONE = 1
    UPPER = 2
    AMBIGUOUS = 3


@dataclass(frozen=True)
class Barriers:
    up: Decimal
    down: Decimal
    horizon: int = 4

    def levels(self, entry: Decimal) -> tuple[Decimal, Decimal]:
        return entry * (1 - self.down), entry * (1 + self.up)

    def exit_price(
        self, entry: Candle, candle: Candle
    ) -> tuple[Decimal, datetime] | None:
        """Определить цену выхода. Для касания сохраняем начало его свечи M15."""
        deadline = entry.start + self.horizon * M15
        if candle.start >= deadline:
            # При пропуске свечи выходим по первому доступному открытию.
            return candle.open, candle.start
        lower, upper = self.levels(entry.open)
        outcome, price = touch(candle, lower, upper)
        if outcome == Outcome.AMBIGUOUS:
            return lower, candle.start
        if price is not None:
            return price, candle.start
        if candle.start + M15 == deadline:
            return candle.close, candle.start
        return None


def touch(
    candle: Candle, lower: Decimal, upper: Decimal
) -> tuple[Outcome, Decimal | None]:
    """Сначала проверить известную цену открытия, затем диапазон свечи."""
    if candle.open <= lower:
        return Outcome.LOWER, candle.open
    if candle.open >= upper:
        return Outcome.UPPER, candle.open
    below, above = candle.low <= lower, candle.high >= upper
    if below and above:
        return Outcome.AMBIGUOUS, None
    if below:
        return Outcome.LOWER, lower
    if above:
        return Outcome.UPPER, upper
    return Outcome.NONE, None


@dataclass(frozen=True)
class EntryWindow:
    index: int
    at: datetime
    features: tuple[tuple[float, ...], ...]


def entry_windows(bars: list[Candle]):
    """Выдать признаки из восьми закрытых M15 на момент входа."""
    features = [
        (
            *map(float, (bar.open, bar.high, bar.low, bar.close, bar.volume)),
            *cyclic_time(bar),
        )
        for bar in bars
    ]
    for i in range(LOOKBACK, len(bars)):
        at = bars[i].start
        local = at.astimezone(MOSCOW)
        first = bars[i - LOOKBACK].start
        if (
            time(10) <= local.time() <= time(17)
            and first.astimezone(MOSCOW).date() == local.date()
            and at - first == LOOKBACK * M15
        ):
            yield EntryWindow(i, at, tuple(features[i - LOOKBACK : i]))


def label_window(
    bars: list[Candle], item: EntryWindow, barriers: Barriers
) -> Outcome | None:
    """Разметить событие на четырёх последовательных свечах после входа."""
    last = item.index + barriers.horizon - 1
    if (
        last >= len(bars)
        or bars[last].start - item.at != (barriers.horizon - 1) * M15
        or bars[last].start.astimezone(MOSCOW).date()
        != item.at.astimezone(MOSCOW).date()
    ):
        return None
    lower, upper = barriers.levels(bars[item.index].open)
    for bar in bars[item.index : last + 1]:
        outcome, _ = touch(bar, lower, upper)
        if outcome != Outcome.NONE:
            return outcome
    return Outcome.NONE
