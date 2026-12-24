"""Стратегии не получают будущие исходы и не изменяют портфель."""

from dataclasses import dataclass
from datetime import datetime, time
from math import isfinite

from tradebot.candles import MOSCOW


@dataclass(frozen=True)
class Forecast:
    p_buy: float
    next_bps: float

    def __post_init__(self):
        if not 0 <= self.p_buy <= 1 or not isfinite(self.next_bps):
            raise ValueError("Недопустимый прогноз")


@dataclass(frozen=True)
class Decision:
    signal: str
    reason: str


@dataclass(frozen=True)
class NextClose:
    threshold: float
    buffer_bps: float
    sell_factor: float

    def __post_init__(self):
        if not (
            0 <= self.threshold <= 1
            and 0 <= self.buffer_bps < float("inf")
            and 0 < self.sell_factor <= 1
        ):
            raise ValueError("Проверьте параметры стратегии")

    def __call__(
        self, at: datetime, invested: bool, prediction: Forecast | None
    ) -> Decision:
        if not invested and not time(10) <= at.astimezone(MOSCOW).time() <= time(17):
            return Decision("HOLD", "Вне времени входа")
        if prediction is None:
            return Decision("SKIP", "Нет обязательного прогноза")
        if not invested:
            buy = prediction.p_buy >= self.threshold
            return Decision(
                "BUY" if buy else "HOLD",
                "Порог входа достигнут" if buy else "Вероятность ниже порога",
            )
        # Сравниваем два момента продажи по правилу next_close из опыта 006.
        sell = prediction.next_bps * self.sell_factor < -self.buffer_bps
        return Decision(
            "SELL" if sell else "HOLD",
            "Снижение превысило порог" if sell else "Условия выхода не выполнены",
        )


def buy_and_hold(at, invested, prediction):
    return (
        Decision("HOLD", "Держать до конца")
        if invested
        else Decision("BUY", "Первый вход")
    )
