"""Загружаем декларации только из известных папок. YAML не содержит пути к Python."""

from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
ALGORITHMS = {"lightgbm": "LightGBM", "lstm": "LSTM"}
TASKS = {"p_buy": 4, "next_bps": 1}


def declaration(algorithm):
    if algorithm not in ALGORITHMS:
        raise ValueError("Неизвестный алгоритм.")
    value = yaml.safe_load(
        (ROOT / algorithm / "model.yaml").read_text(encoding="utf-8")
    )
    if (
        value.get("id") != algorithm
        or value.get("tasks") != list(TASKS)
        or not value.get("family")
    ):
        raise ValueError("Несовместимое описание задач модели.")
    return value


def adapter(algorithm):
    if algorithm == "lightgbm":
        from models.lightgbm import model
    elif algorithm == "lstm":
        from models.training import pytorch as model
    else:
        raise ValueError("Неизвестный алгоритм.")
    return model


def parameters(algorithm, overrides=None):
    declaration(algorithm)
    defaults = yaml.safe_load(
        (ROOT / algorithm / "defaults.yaml").read_text(encoding="utf-8")
    )
    if overrides is not None:
        if not isinstance(overrides, dict) or overrides.keys() - defaults.keys():
            raise ValueError("Неизвестные параметры обучения.")
        defaults.update(overrides)
    adapter(algorithm).validate(defaults)
    if algorithm == "lstm":
        from models.torch_forecast import resolve_optimizer

        return resolve_optimizer(defaults)
    return defaults


def weight_names(algorithm):
    return ("best.pt", "last.ckpt") if algorithm == "lstm" else ("best.txt", "last.txt")


def estimates(algorithm, x, params, name, folder):
    y = np.asarray(
        adapter(algorithm).predict(x, params, name=name, folder=folder), dtype=float
    )
    if y.shape != (len(x),) or not np.isfinite(y).all():
        raise ValueError(f"Некорректный прогноз {name}")
    if name == "p_buy" and ((y < 0) | (y > 1)).any():
        raise ValueError("Вероятность вне диапазона [0, 1].")
    return y
