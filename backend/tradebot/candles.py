from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import groupby, pairwise
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")
M5 = timedelta(minutes=5)
M15 = 3 * M5
M15_LOOKBACK = 8


@dataclass(frozen=True)
class Candle:
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self):
        if (
            self.start.utcoffset() != timedelta(0)
            or self.start.minute % 5
            or self.start.second
            or self.start.microsecond
        ):
            raise ValueError("Метка свечи должна быть на сетке M5 в UTC.")
        values = (self.open, self.high, self.low, self.close, self.volume)
        if (
            not all(value.is_finite() for value in values)
            or not 0 < self.low <= min(self.open, self.close)
            or self.high < max(self.open, self.close)
            or self.volume < 0
        ):
            raise ValueError("Некорректные цены или объём свечи.")


def window_status(bars: list[Candle], index: int, lookback: int = M15_LOOKBACK) -> str:
    """Для упорядоченных M15 проверяем только прошлое и текущую свечу."""
    first = index - lookback + 1
    if first < 0:
        return "warmup"
    start, end = bars[first].start, bars[index].start
    if start.astimezone(MOSCOW).date() != end.astimezone(MOSCOW).date():
        return "warmup"
    if end - start != (lookback - 1) * M15:
        return "gap"
    return "ready"


def validate_order(candles: list[Candle]) -> None:
    if any(left.start >= right.start for left, right in pairwise(candles)):
        raise ValueError("Обнаружен дубль или нарушен порядок меток свечей.")


def require_months(candles: list[Candle], start: datetime, stop: datetime) -> None:
    """Проверка покрытия месяцев по началу свечи, без предположений о торговых днях."""
    months = {bar.start.astimezone(MOSCOW).strftime("%Y-%m") for bar in candles}
    cursor = start.astimezone(MOSCOW)
    missing = []
    while cursor < stop:
        name = cursor.strftime("%Y-%m")
        if name not in months:
            missing.append(name)
        cursor = (cursor.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                  + timedelta(days=32)).replace(day=1)
    if missing:
        raise ValueError("Нет свечей за месяцы МСК " + ", ".join(missing))


def fifteen_minute_bars(candles: list[Candle]) -> tuple[list[Candle], int]:
    """Собрать M15 из троек M5 и посчитать неполные интервалы."""
    validate_order(candles)
    result = []
    incomplete = 0

    def bucket(candle: Candle) -> datetime:
        return candle.start.replace(minute=candle.start.minute // 15 * 15)

    for start, group in groupby(candles, key=bucket):
        bars = list(group)
        if [bar.start for bar in bars] != [start, start + M5, start + 2 * M5]:
            incomplete += 1
            continue
        result.append(
            Candle(
                start=start,
                open=bars[0].open,
                high=max(bar.high for bar in bars),
                low=min(bar.low for bar in bars),
                close=bars[-1].close,
                volume=sum((bar.volume for bar in bars), Decimal(0)),
            )
        )
    return result, incomplete
