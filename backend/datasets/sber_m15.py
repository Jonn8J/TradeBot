"""История M15. SBER и даты базового варианта служат значениями по умолчанию."""

import csv
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from research.rolling_exit import close_windows, target_rows
from tradebot.candles import M15, MOSCOW, Candle, require_months, validate_order

SYMBOL = "SBER@MISX"
DATES = ("2023-08-01", "2026-08-01", "2026-09-01", "2026-12-01")
TRAIN, VALID, TEST, STOP = (
    datetime.fromisoformat(day).replace(tzinfo=MOSCOW).astimezone(UTC) for day in DATES
)


def checked_symbol(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Нужен тикер MISX.")
    symbol = value.strip().upper()
    if "@" not in symbol:
        symbol += "@MISX"
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,23}@MISX", symbol):
        raise ValueError("Укажите тикер MISX, например SBER или SBER@MISX.")
    return symbol


def bounds(*days):
    """Даты задаются по Москве, последняя полночь в выборку не входит."""
    try:
        dates = [date.fromisoformat(day) for day in days]
    except (TypeError, ValueError) as exc:
        raise ValueError("Укажите даты в формате ГГГГ-ММ-ДД.") from exc
    if [d.isoformat() for d in dates] != list(days) or any(
        a >= b for a, b in pairwise(dates)
    ):
        raise ValueError("Ожидаются возрастающие даты ГГГГ-ММ-ДД.")
    return tuple(
        datetime.fromisoformat(day).replace(tzinfo=MOSCOW).astimezone(UTC)
        for day in days
    )


@dataclass(frozen=True)
class Study:
    symbol: str = SYMBOL
    dates: tuple[str, ...] = DATES

    def __post_init__(self):
        if len(self.dates) != 4:
            raise ValueError("Нужны четыре даты обучения, валидации и проверки.")
        object.__setattr__(self, "symbol", checked_symbol(self.symbol))
        bounds(*self.dates)

    def test_period(self, start=None, end=None):
        days = (start or self.dates[2], end or self.dates[3])
        begin, stop = bounds(*days)
        if days[0] < self.dates[2]:
            raise ValueError("Проверка пересекается с обучением или валидацией.")
        return begin, stop


def csv_bars(path: Path, start: datetime, stop: datetime, symbol=SYMBOL):
    """Формат выгрузки Finam из практики. Метка CSV означает начало свечи."""
    expected = symbol.split("@")[0] + "_M15.csv"
    if path.name != expected:
        raise ValueError(f"Для {symbol} нужен файл {expected}.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != [
            "start_msk",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]:
            raise ValueError("Нужны start_msk и OHLCV.")
        for line, row in enumerate(reader, 2):
            if len(row) != 6:
                raise ValueError(
                    f"CSV, строка {line}: ожидаются время и пять значений OHLCV."
                )
            at = datetime.fromisoformat(row[0])
            if at.utcoffset() != timedelta(hours=3):
                raise ValueError("Нужна метка времени с часовым поясом МСК.")
            if start <= at < stop:
                yield Candle(at.astimezone(UTC), *map(Decimal, row[1:]))


def database_bars(start: datetime, stop: datetime, symbol=SYMBOL, previous=0):
    """Только явный выбор уже настроенной БД. Сервер не создаём и не запускаем."""
    from os import environ

    from sqlalchemy import create_engine

    from Database.candle_store import CandleStore, list_candle_series

    if not environ.get("TRADEBOT_DATABASE_URL"):
        raise ValueError(
            "Для PostgreSQL укажите TRADEBOT_DATABASE_URL или выберите CSV."
        )
    engine = create_engine(environ["TRADEBOT_DATABASE_URL"])
    try:
        available = sorted(
            s.symbol
            for s in list_candle_series(engine)
            if s.source == "finam" and s.timeframe == 15
        )
        if symbol not in available:
            raise ValueError(
                f"В базе нет {symbol} M15 Finam. Доступны: {', '.join(available) or 'нет M15'}."
            )
        store = CandleStore(engine, symbol, "finam", 15)
        return store.preceding(start, previous) + store.read_cached(start, stop)
    finally:
        engine.dispose()


def read_bars(
    path: Path | None, start: datetime, stop: datetime, symbol=SYMBOL
) -> list[Candle]:
    symbol = checked_symbol(symbol)
    bars = (
        list(csv_bars(path, start, stop, symbol))
        if path
        else database_bars(start, stop, symbol)
    )
    validate_order(bars)
    if not bars or any(bar.start.minute % 15 for bar in bars):
        raise ValueError("Пустая история или нарушена сетка M15.")
    require_months(bars, start, stop)
    return bars


def split_windows(bars: list[Candle], start: datetime, stop: datetime):
    """Границы относятся к началам свечей. На выходе время решения равно закрытию."""
    rows = [r for r in close_windows(bars) if start <= r.at - M15 < stop]
    if not rows:
        raise ValueError("Нет полных окон из восьми последовательных M15.")
    # Все окна нужны симулятору. Будущая метка ограничивает только отбор и оценку.
    indices = {n: target_rows(rows, (start, stop), n) for n in (1, 4)}
    if not all(indices.values()):
        raise ValueError("Недостаточно зрелых меток для оценки на выбранном участке.")
    return rows, indices
