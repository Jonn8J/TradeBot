"""Восстановить веса, сверить контроль на CPU, подготовить исследовательский прогноз."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import lightgbm as lgb
import numpy as np

from datasets.sber_m15 import Study, checked_symbol, read_bars, split_windows
from models.baseline.train import arguments, code_version, matrix, targets, write_json
from research.first_touch import FEATURES, LOOKBACK
from research.report import data_hash
from tradebot.candles import M15, MOSCOW, validate_order, window_status


def load_checked(folder: Path, name: str, info):
    task = info["tasks"][name]
    path = folder / (name + ".txt")
    model_bytes = path.read_bytes()
    if hashlib.sha256(model_bytes).hexdigest() != task["sha256"]:
        raise ValueError(f"Контрольная сумма весов {name} не совпала.")
    booster = lgb.Booster(model_str=model_bytes.decode("utf-8"))
    expected = task["control_y"]
    actual = booster.predict(
        np.asarray([info["control_x"]], dtype=np.float32), num_threads=1
    )
    if not np.isclose(actual[0], expected, atol=1e-8, rtol=0):
        raise ValueError(f"Прогноз {name} не прошёл контроль на CPU.")
    return booster


def candle_row(bar):
    return {
        "at": (bar.start + M15).astimezone(MOSCOW).isoformat(),
        **{name: float(getattr(bar, name)) for name in FEATURES[:5]},
    }


def predict(bars, folder: Path, source: str, *, symbol=None, start=None, end=None):
    """Каждый прогноз получает собственный каталог, исходная модель неизменна."""
    started = perf_counter()
    info = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    study = Study(info["symbol"], tuple(info["dates_msk_end_exclusive"]))
    symbol = checked_symbol(symbol or study.symbol)
    begin, stop = study.test_period(start, end)
    validate_order(bars)
    if (
        info["model"] != "LightGBM"
        or info["timeframe"] != "M15"
        or tuple(info["features"]) != tuple(FEATURES)
        or info["lookback"] != LOOKBACK
        or any(not begin <= b.start < stop or b.start.minute % 15 for b in bars)
    ):
        raise ValueError("Несовместимые данные, признаки или период проверки.")
    rows, indices = split_windows(bars, begin, stop)
    coverage = Counter(window_status(bars, i) for i in range(len(bars)))
    x = matrix(rows).reshape(len(rows), -1)
    predictions = {}
    for name in ("p_buy", "next_bps"):
        estimates = load_checked(folder, name, info).predict(
            x, num_threads=info["parameters"]["threads"]
        )
        if not np.isfinite(estimates).all():
            raise ValueError("Модель вернула нечисловое значение.")
        predictions[name] = estimates

    buy, nxt = predictions["p_buy"], predictions["next_bps"]
    # Разметка нужна только для агрегированных метрик. Для симуляции оставляем все прогнозы.
    actual_buy = targets(rows, indices[4], 4, info["roundtrip_bps"]).astype(np.float64)
    actual_next = np.asarray([rows[i].next_bps for i in indices[1]])
    metrics = {
        "mae_bps": float(np.mean(np.abs(nxt[indices[1]] - actual_next))),
        "zero_mae_bps": float(np.mean(np.abs(actual_next))),
        "brier": float(np.mean((buy[indices[4]] - actual_buy) ** 2)),
        "reference_brier": float(np.mean((info["train_frequency"] - actual_buy) ** 2)),
        "scored_buy": len(actual_buy),
        "scored_next": len(actual_next),
        "decisions": len(rows),
        "bars": len(bars),
        "warmup": coverage["warmup"],
        "gap": coverage["gap"],
        "unscored_buy": len(rows) - len(actual_buy),
        "unscored_next": len(rows) - len(actual_next),
    }
    settings = {k: v for k, v in info.items() if k != "control_x"}
    forecast_id = uuid4().hex
    start_day, end_day = start or study.dates[2], end or study.dates[3]
    settings.update(
        {
            "forecast_version": 2,
            "forecast_id": forecast_id,
            "forecast_code": code_version(),
            "symbol": symbol,
            "training_symbol": study.symbol,
            "dates_msk_end_exclusive": [*study.dates[:2], start_day, end_day],
            "validation_end_msk_exclusive": study.dates[2],
            "metrics": metrics,
            "test_sha256": data_hash(bars),
            "predict_seconds": perf_counter() - started,
            "status": "exploratory",
        }
    )
    payload = {
        "symbol": symbol,
        "timeframe": "M15",
        "source": source,
        "settings": settings,
        "candles": [candle_row(b) for b in bars],
        "forecasts": [
            {
                "at": row.at.astimezone(MOSCOW).isoformat(),
                "p_buy": float(p),
                "next_bps": float(r),
            }
            for row, p, r in zip(rows, buy, nxt, strict=True)
        ],
    }
    settings["forecasts_sha256"] = hashlib.sha256(
        json.dumps(
            payload["forecasts"], sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    name = f"{symbol.split('@')[0]}_M15_{start_day}_to_{end_day}_{forecast_id[:10]}"
    output = folder / "forecasts" / name
    output.mkdir(parents=True, exist_ok=False)
    report = f"""# Прогноз {symbol} · M15

Обучение {study.symbol}, с {study.dates[0]} до {study.dates[1]}. Валидация до {study.dates[2]}.
Проверка с {start_day} до {end_day}. Конечные даты исключены, МСК. Разведочный результат.

| Показатель | Значение |
|---|---:|
| Свечей | {len(bars)} |
| Прогнозов | {len(rows)} |
| Прогрев в начале дня или выборки | {coverage["warmup"]} |
| Разрыв внутри входного окна | {coverage["gap"]} |
| Brier / частота обучения | {metrics["brier"]:.6f} / {metrics["reference_brier"]:.6f} |
| MAE / нулевая доходность, б.п. | {metrics["mae_bps"]:.6f} / {metrics["zero_mae_bps"]:.6f} |
| Оценено / нет полной цели на 4 свечи | {len(actual_buy)} / {metrics["unscored_buy"]} |
| Оценено / нет полной цели на 1 свечу | {len(actual_next)} / {metrics["unscored_next"]} |

Разрыв означает число окон, потерявших непрерывность. По нему нельзя определить число пропущенных котировок.
Прогноз без созревшей метки сохраняется для симуляции. Для обеих ошибок меньшее значение лучше.

ID обучения `{info["id"]}` · ID прогноза `{forecast_id}`
"""
    (output / "summary.md").write_text(report, encoding="utf-8")
    # Публикуем готовый файл последним. B03 не видит частично записанный JSON.
    temporary = output / "forecast.tmp"
    write_json(temporary, payload)
    temporary.rename(output / "forecast.json")
    print("Сохранён прогноз:", output / "forecast.json")
    return metrics


if __name__ == "__main__":
    args = arguments(__doc__)
    model = json.loads((args.folder / "model.json").read_bytes())
    study = Study(model["symbol"], tuple(model["dates_msk_end_exclusive"]))
    print(
        predict(
            read_bars(args.csv, *study.test_period(), study.symbol),
            args.folder,
            "Finam CSV" if args.csv else "Finam DB",
        )
    )
