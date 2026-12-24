"""Признаки одного ряда M15. Сначала считаем значения, затем отдельно обучаем шкалы."""

from dataclasses import dataclass

import numpy as np

from models.hourly_forecast import cyclic_time
from tradebot.candles import Candle, validate_order


@dataclass(frozen=True)
class FeatureConfig:
    scaling: str = "none"
    log_volume: bool = False
    sma: int | None = None
    rsi: int | None = None
    atr: int | None = None
    cyclic: bool = True

    def __post_init__(self):
        if self.scaling not in ("none", "standard", "minmax"):
            raise ValueError("Шкала должна быть none, standard или minmax.")
        if type(self.log_volume) is not bool or type(self.cyclic) is not bool:
            raise ValueError("Для log_volume и cyclic ожидаются логические значения.")
        for name, period in self.indicators:
            if type(period) is not int or period < 1:
                raise ValueError(f"Период {name} должен быть положительным целым.")

    @property
    def indicators(self):
        for name in ("sma", "rsi", "atr"):
            period = getattr(self, name)
            if period is not None:
                yield name, period

    @property
    def names(self) -> tuple[str, ...]:
        volume = "log_volume" if self.log_volume else "volume"
        numeric = tuple(f"{name}_{period}" for name, period in self.indicators)
        time = ("time_sin", "time_cos") if self.cyclic else ()
        return ("open", "high", "low", "close", volume, *numeric, *time)

    def warmup(self, lookback: int, manual: int | None = None) -> int:
        """Число предыдущих баров до решения. Ручное значение уже включает окно."""
        if type(lookback) is not int or lookback < 1:
            raise ValueError("Длина входного окна должна быть положительным целым.")
        # RSI и ATR требуют ещё одно закрытие перед началом своего периода.
        previous = max((self.sma or 1) - 1, self.rsi or 0, self.atr or 0)
        minimum = previous + lookback - 1
        if manual is None:
            return minimum
        if type(manual) is not int or manual < minimum:
            raise ValueError(f"Нужно минимум {minimum} предыдущих свечей для прогрева.")
        return manual


def _mean(values, period):
    """Только полные окна, привязанные к правому краю."""
    if len(values) < period:
        return np.empty(0)
    return np.lib.stride_tricks.sliding_window_view(values, period).mean(axis=1)


def build_features(bars: list[Candle], config: FeatureConfig) -> np.ndarray:
    """Каждая строка доступна на закрытии соответствующей свечи.

    Индикаторы используют последние доступные наблюдения, включая прошлую
    сессию. Допуск самого входного окна по времени проверяется отдельно.
    """
    validate_order(bars)
    if any(bar.start.minute % 15 for bar in bars):
        raise ValueError("Свечи должны лежать на сетке M15.")
    result = np.full((len(bars), len(config.names)), np.nan)
    if not bars:
        return result
    result[:, :5] = [(b.open, b.high, b.low, b.close, b.volume) for b in bars]
    if not np.isfinite(result[:, :5]).all():
        raise ValueError("OHLCV не представимы конечными числами.")
    if config.log_volume:
        result[:, 4] = np.log1p(result[:, 4])
    if config.cyclic:
        result[:, -2:] = [cyclic_time(b) for b in bars]

    high, low, close = result[:, 1:4].T
    for column, (name, period) in enumerate(config.indicators, start=5):
        if name == "sma":
            result[period - 1 :, column] = _mean(close, period)
        elif name == "rsi":
            # Простой RSI без рекурсивного сглаживания. На плоском участке — 50.
            change = np.diff(close)
            up = _mean(np.maximum(change, 0), period)
            down = _mean(np.maximum(-change, 0), period)
            total = up + down
            result[period:, column] = np.divide(
                100 * up, total, out=np.full_like(up, 50.0), where=total > 0
            )
        elif name == "atr":
            # Простой ATR включает разрыв между предыдущим закрытием и новой свечой.
            span = np.maximum(high[1:], close[:-1]) - np.minimum(low[1:], close[:-1])
            result[period:, column] = _mean(span, period)
    return result


def fit_scaler(values: np.ndarray, train_indices, config: FeatureConfig) -> dict:
    """Вызывающий передаёт индексы входных строк train, без прогрева и будущего.

    Одна свеча может попасть во многие обучающие окна. Учитываем её один раз.
    """
    if values.ndim != 2 or values.shape[1] != len(config.names):
        raise ValueError("Ширина матрицы не соответствует набору признаков.")
    indices = np.asarray(list(train_indices))
    if indices.size == 0 or indices.dtype.kind not in "iu":
        raise ValueError("Нужны целые индексы обучающих строк.")
    indices = np.unique(indices)
    if indices[0] < 0 or indices[-1] >= len(values):
        raise ValueError("Индекс за границами матрицы признаков.")
    train = values[indices]
    if not np.isfinite(train).all():
        raise ValueError("В обучение попали незрелые или некорректные признаки.")

    width = train.shape[1]
    numeric = width - 2 if config.cyclic else width
    offset, scale = np.zeros(width), np.ones(width)
    # Синус и косинус всегда оставляем на единичной окружности.
    if config.scaling == "standard":
        offset[:numeric] = train[:, :numeric].mean(axis=0)
        scale[:numeric] = train[:, :numeric].std(axis=0)
    elif config.scaling == "minmax":
        offset[:numeric] = train[:, :numeric].min(axis=0)
        scale[:numeric] = np.ptp(train[:, :numeric], axis=0)
    scale[scale == 0] = 1
    return {
        "scaling": config.scaling,
        "names": list(config.names),
        "rows": len(indices),
        "offset": offset.tolist(),
        "scale": scale.tolist(),
    }


def transform(values: np.ndarray, scaler: dict) -> np.ndarray:
    """Применить сохранённую шкалу без подгонки и обрезки новых экстремумов."""
    offset = np.asarray(scaler["offset"], dtype=float)
    scale = np.asarray(scaler["scale"], dtype=float)
    if (
        values.ndim != 2
        or offset.shape != (values.shape[1],)
        or scale.shape != offset.shape
    ):
        raise ValueError("Размер шкалы не соответствует матрице признаков.")
    if (
        not np.isfinite(offset).all()
        or not np.isfinite(scale).all()
        or (scale <= 0).any()
    ):
        raise ValueError("Некорректные параметры масштабирования.")
    return (values - offset) / scale
