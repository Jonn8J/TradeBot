"""Цели базового варианта. Индексы относятся к решениям, метки нужны только для обучения и оценки."""

from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

    from datasets.prepare import Samples


def target_spec(name: str, roundtrip_bps: float) -> dict:
    """Машиночитаемое описание вместе с формулой для паспорта модели."""
    spec = {
        "name": name,
        "timeframe": "M15",
        "reference": "C0 = signal close",
        "availability": "consecutive closes within the same Moscow date and split",
    }
    if name == "p_buy":
        if not isfinite(roundtrip_bps) or roundtrip_bps < 0:
            raise ValueError("Нужен конечный неотрицательный порог роста в б.п.")
        return {
            **spec,
            "horizon": 4,
            "unit": "probability",
            "formula": "P(max(10000 * (Ck / C0 - 1) for k in 1..4) > roundtrip_bps)",
            "roundtrip_bps": float(roundtrip_bps),
        }
    if name == "next_bps":
        return {
            **spec,
            "horizon": 1,
            "unit": "bps",
            "formula": "10000 * (C1 / C0 - 1) before costs",
        }
    raise ValueError(f"Неизвестная цель {name}.")


def labels(samples: Samples, name: str, roundtrip_bps: float) -> np.ndarray:
    """Отбираем полные горизонты до сравнения с порогом, иначе NaN станет классом 0."""
    import numpy as np

    spec = target_spec(name, roundtrip_bps)
    indices = samples.eligible[spec["horizon"]]
    if name == "p_buy":
        returns = samples.hour_bps[indices]
        if not np.isfinite(returns).all():
            raise ValueError("В разметке p_buy есть неполная или некорректная цель.")
        return (returns.max(axis=1) > spec["roundtrip_bps"]).astype(np.float32)
    result = samples.next_bps[indices].astype(np.float32)
    if not np.isfinite(result).all():
        raise ValueError("В разметке next_bps есть неполная или некорректная цель.")
    return result
