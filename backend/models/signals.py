"""Общий формат сигнала торговой стратегии."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Signal:
    """Целевая позиция и момент, с которого сигнал доступен."""

    available_at: datetime
    invested: bool
