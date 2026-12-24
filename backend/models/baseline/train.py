"""Обучение двух целей 006 на CPU. Прогноз тестовых месяцев здесь не вычисляется."""

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import lightgbm as lgb
import numpy as np

from datasets.sber_m15 import TEST, TRAIN, Study, bounds, read_bars, split_windows
from models.lightgbm.train import fit_booster
from research.first_touch import FEATURES, LOOKBACK
from research.model_files import default_config
from research.report import data_hash
from research.rolling_exit import buy_threshold, is_entry_time
from tradebot.commission import INVESTOR_MAX_BPS

# BUY относится к исходному событию. Изменение издержек симуляции не меняет его смысл.
FEE = float(INVESTOR_MAX_BPS)
SLIP = 2
ROUNDTRIP = 10_000 * (
    (1 + FEE / 10_000)
    * (1 + SLIP / 10_000)
    / ((1 - FEE / 10_000) * (1 - SLIP / 10_000))
    - 1
)
ACCEPTANCE = 0.10


def matrix(rows):
    return np.asarray([r.features for r in rows], dtype=np.float32)


def targets(rows, indices, horizon, threshold):
    if horizon == 1:
        return np.asarray([rows[i].next_bps for i in indices], dtype=np.float32)
    return np.asarray(
        [max(rows[i].hour_bps) > threshold for i in indices], dtype=np.float32
    )


def write_json(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, allow_nan=False, indent=2)


def code_version():
    """В архиве без Git не приписываем запуску вымышленную ревизию."""
    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").exists():
        return None
    try:

        def git(*args):
            return subprocess.check_output(
                ["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=5
            ).strip()

        return {
            "commit": git("rev-parse", "HEAD").decode("ascii"),
            "dirty": bool(git("status", "--porcelain", "--", "backend")),
        }
    except (OSError, subprocess.SubprocessError):
        return None


def fit(bars, folder: Path, source: str, study=Study()):
    begin, validation, cutoff, _ = bounds(*study.dates)
    started = perf_counter()
    if any(not begin <= b.start < cutoff for b in bars):
        raise ValueError("Переданы данные вне периода обучения и валидации.")
    train, train_i = split_windows(bars, begin, validation)
    valid, valid_i = split_windows(bars, validation, cutoff)
    x_train, x_valid = matrix(train), matrix(valid)
    params = default_config("lightgbm")
    folder.mkdir(parents=True, exist_ok=False)
    info = {
        "id": uuid4().hex,
        "symbol": study.symbol,
        "model": "LightGBM",
        "timeframe": "M15",
        "source": source,
        "training_code": code_version(),
        "dates_msk_end_exclusive": study.dates,
        "parameters": params,
        "features": FEATURES,
        "lookback": LOOKBACK,
        "preprocessing": "identity / float32",
        "history_sha256": data_hash(bars),
        "history_count": len(bars),
        "roundtrip_bps": ROUNDTRIP,
        "fee_bps": FEE,
        "slippage_bps": SLIP,
        "acceptance": ACCEPTANCE,
        "entry_msk": ["10:00", "17:00"],
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "lightgbm": lgb.__version__,
        },
        "control_x": x_valid[0].reshape(-1).tolist(),
        "tasks": {},
    }
    for name, horizon, objective in (
        ("p_buy", 4, {"objective": "binary", "metric": "binary_logloss"}),
        ("next_bps", 1, {"objective": "regression", "metric": "l2"}),
    ):
        ti, vi = train_i[horizon], valid_i[horizon]
        y_train = targets(train, ti, horizon, ROUNDTRIP)
        y_valid = targets(valid, vi, horizon, ROUNDTRIP)
        weights = folder / (name + ".txt")
        _, history = fit_booster(
            x_train[ti],
            y_train,
            x_valid[vi],
            y_valid,
            params,
            weights=weights,
            objective=objective,
        )
        booster = lgb.Booster(model_str=weights.read_text(encoding="utf-8"))
        estimates = booster.predict(
            x_valid.reshape(len(valid), -1), num_threads=params["threads"]
        )
        if not np.isfinite(estimates).all():
            raise ValueError("Нечисловые прогнозы на валидации.")
        if name == "p_buy":
            scores = [
                p for r, p in zip(valid, estimates, strict=True) if is_entry_time(r.at)
            ]
            info["entry_threshold"] = buy_threshold(scores, ACCEPTANCE)
            info["train_frequency"] = float(y_train.mean(dtype=np.float64))
        info["tasks"][name] = {
            "horizon": horizon,
            "objective": objective,
            "train_count": len(ti),
            "valid_count": len(vi),
            **history,
            "control_y": float(estimates[0]),
            "sha256": hashlib.sha256(weights.read_bytes()).hexdigest(),
        }
    info["fit_seconds"] = perf_counter() - started
    # Паспорт пишется последним. Неполные папки без него непригодны для прогноза.
    write_json(folder / "model.json", info)
    return info


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--csv", type=Path)
    inputs.add_argument(
        "--db", action="store_true", help="Использовать TRADEBOT_DATABASE_URL"
    )
    parser.add_argument("--folder", type=Path, required=True)
    return parser.parse_args()


if __name__ == "__main__":
    args = arguments(__doc__)
    info = fit(
        read_bars(args.csv, TRAIN, TEST),
        args.folder,
        "Finam CSV" if args.csv else "Finam DB",
    )
    print("Сохранено", args.folder, info["id"], "BUY >=", info["entry_threshold"])
