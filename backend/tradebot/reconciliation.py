"""Сверка ответа с локальным снимком. Время свечи обозначает её начало."""

from dataclasses import dataclass
from datetime import datetime

from tradebot.candles import Candle, validate_order


def values(bar: Candle):
    # Десятичные значения сохраняем в журнале без округления через float.
    return {
        name: str(getattr(bar, name))
        for name in ("open", "high", "low", "close", "volume")
    }


@dataclass(frozen=True)
class Comparison:
    new: list[Candle]
    changed: list[tuple[Candle, Candle]]
    only_local: list[datetime]

    def history(self, approved: bool) -> dict:
        return {
            "only_local": [t.isoformat() for t in self.only_local],
            "corrections": [
                {
                    "at": old.start.isoformat(),
                    "old": values(old),
                    "new": values(new),
                    "applied": approved,
                }
                for old, new in self.changed
            ],
        }


def compare_window(local, remote, lower, upper, timeframe) -> Comparison:
    """Наличие свечей определяем по меткам. Пропуски не заполняем синтетически."""
    if lower >= upper or timeframe <= 0:
        raise ValueError("Неверные границы окна или таймфрейм.")
    for rows in (local, remote):
        validate_order(rows)
        for bar in rows:
            if not lower <= bar.start < upper:
                raise ValueError("Свеча за пределами окна.")
            # Для H4/D1 начало определяется сессией, а не полуночью UTC.
            if timeframe <= 60 and bar.start.minute % timeframe:
                raise ValueError("Свеча не попадает на сетку таймфрейма.")
    before = {bar.start: bar for bar in local}
    after = {bar.start: bar for bar in remote}
    return Comparison(
        new=[bar for bar in remote if bar.start not in before],
        changed=[
            (before[t], bar)
            for t, bar in after.items()
            if t in before and before[t] != bar
        ],
        only_local=[t for t in before if t not in after],
    )
