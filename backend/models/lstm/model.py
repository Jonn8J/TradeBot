"""Один числовой выход на окно. Смысл выхода и функцию потерь задаёт задача."""

import math

from models.lstm.train import LSTMRegressor


def validate_architecture(params):
    for key in ("hidden_size", "layers"):
        if type(params[key]) is not int or params[key] < 1:
            raise ValueError(f"{key} должен быть положительным целым.")
    p = params["dropout"]
    if type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p < 1:
        raise ValueError("dropout должен лежать в [0, 1).")


def build_model(feature_count, params):
    # Сохраняем тот же прямой проход, что в проверенной сети эксперимента 006.
    return LSTMRegressor(
        feature_count,
        params["hidden_size"],
        layers=params["layers"],
        dropout=params["dropout"],
    )
