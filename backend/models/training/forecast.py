"""B02. Оценка исходов отделена от прогнозов для стратегии."""

import hashlib
import json
from datetime import timedelta
from time import perf_counter
from uuid import uuid4

import numpy as np

from datasets.prepare import load_period, prediction_samples
from datasets.sber_m15 import checked_symbol
from datasets.targets import labels, target_spec
from models.baseline.predict import candle_row
from models.baseline.train import code_version
from models.training.catalog import (
    ALGORITHMS,
    TASKS,
    estimates,
    parameters,
    weight_names,
)
from models.training.run import checksum, digest, publish, unpack
from research.report import data_hash
from tradebot.candles import MOSCOW


def load_model(folder):
    info = json.loads((folder / "model.json").read_bytes())
    if info.pop("model_sha256", None) != digest(info) or info["model_version"] != 1:
        raise ValueError("Повреждён или несовместим паспорт модели.")
    algorithm = info["algorithm"]
    plan = unpack(info["plan"])
    if (
        info["model"] != ALGORITHMS.get(algorithm)
        or info["timeframe"] != "M15"
        or info["symbol"] != plan.study.symbol
        or tuple(info["dates_msk_end_exclusive"]) != plan.study.dates
        or info["features"] != list(plan.features.names)
        or info["lookback"] != plan.lookback
        or info["scaler"]["names"] != info["features"]
        or info["scaler"]["scaling"] != plan.features.scaling
        or info["targets"] != {n: target_spec(n, info["roundtrip_bps"]) for n in TASKS}
    ):
        raise ValueError("Несовместимые признаки, шкала или цели.")
    params = parameters(algorithm, info["parameters"])
    if params != info["parameters"]:
        raise ValueError("Неполная конфигурация модели.")
    control = np.array([info.pop("control_x")], dtype=np.float32)
    for name in TASKS:
        task = info["tasks"][name]
        if checksum(folder / name / weight_names(algorithm)[0]) != task["sha256"]:
            raise ValueError(f"Контрольная сумма весов {name} не совпала.")
        actual = estimates(algorithm, control, params, name, folder / name)[0]
        if not np.isclose(
            actual,
            task["control_y"],
            rtol=0,
            atol=1e-8 if algorithm == "lightgbm" else 1e-5,
        ):
            raise ValueError(f"Контроль на CPU не пройден для {name}.")
    return info, plan


def distribution(y):
    return {key: float(getattr(y, key)()) for key in ("min", "max", "mean", "std")}


def evaluate(samples, predictions, info):
    counts = samples.counts
    n = len(samples.x)
    i, j = samples.eligible[1], samples.eligible[4]
    next_actual = samples.next_bps[i]
    buy_actual = labels(samples, "p_buy", info["roundtrip_bps"]).astype(float)
    metrics = dict(
        bars=counts["bars"],
        decisions=n,
        scored_buy=len(j),
        scored_next=len(i),
        unscored_buy=n - len(j),
        unscored_next=n - len(i),
        warmup=counts.get("warmup", 0) + counts.get("history", 0),
        gap=sum(counts.get(k, 0) for k in ("gap", "indicator_gap", "break")),
        distribution={name: distribution(y) for name, y in predictions.items()},
    )
    if i:
        metrics.update(
            mae_bps=float(np.abs(predictions["next_bps"][i] - next_actual).mean()),
            zero_mae_bps=float(np.abs(next_actual).mean()),
        )
    if j:
        metrics.update(
            brier=float(((predictions["p_buy"][j] - buy_actual) ** 2).mean()),
            reference_brier=float(((info["train_frequency"] - buy_actual) ** 2).mean()),
        )
    points = []
    for name, ids, actual in [("p_buy", j, buy_actual), ("next_bps", i, next_actual)]:
        facts = dict(zip(ids, actual, strict=True))
        for index, at in enumerate(samples.decisions):
            value = float(predictions[name][index])
            fact = float(facts[index]) if index in facts else None
            points.append(
                dict(
                    at=at.astimezone(MOSCOW).isoformat(),
                    task=name,
                    prediction=value,
                    actual=fact,
                    available_at=(at + timedelta(minutes=15 * TASKS[name]))
                    .astimezone(MOSCOW)
                    .isoformat()
                    if fact is not None
                    else None,
                    error=value - fact if fact is not None else None,
                    missing="Нет полного непрерывного горизонта внутри периода и дня"
                    if fact is None
                    else None,
                )
            )
    return metrics, points


def predict(folder, path, *, symbol=None, start=None, end=None):
    started = perf_counter()
    info, plan = load_model(folder)
    study = plan.study
    begin, stop = study.test_period(start, end)
    symbol = checked_symbol(symbol or study.symbol)
    if symbol != study.symbol:
        from dataclasses import replace

        if plan.breaks:
            raise ValueError(
                "При смене инструмента нельзя переносить его календарь перерывов."
            )
        plan = replace(plan, study=replace(study, symbol=symbol))
    history = load_period(plan, path, begin, stop)
    bars = [b for b in history if begin <= b.start < stop]
    sample = prediction_samples(plan, history, begin, stop, info["scaler"])
    predictions = {
        name: estimates(
            info["algorithm"], sample.x, info["parameters"], name, folder / name
        )
        for name in TASKS
    }
    metrics, points = evaluate(sample, predictions, info)
    rows = [
        dict(
            at=at.astimezone(MOSCOW).isoformat(), p_buy=float(buy), next_bps=float(nxt)
        )
        for at, buy, nxt in zip(
            sample.decisions, predictions["p_buy"], predictions["next_bps"], strict=True
        )
    ]
    uid = uuid4().hex
    start, end = start or study.dates[2], end or study.dates[3]
    info.update(
        forecast_version=4,
        forecast_id=uid,
        forecast_code=code_version(),
        symbol=symbol,
        training_symbol=study.symbol,
        dates_msk_end_exclusive=[*study.dates[:2], start, end],
        validation_end_msk_exclusive=study.dates[2],
        metrics=metrics,
        test_sha256=data_hash(bars),
        prediction_history_sha256=data_hash(history),
        predict_seconds=perf_counter() - started,
        status="exploratory",
        forecasts_sha256=hashlib.sha256(
            json.dumps(
                rows, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest(),
    )
    out = (
        folder / "forecasts" / f"{symbol.split('@')[0]}_M15_{start}_to_{end}_{uid[:10]}"
    )
    out.mkdir(parents=True, exist_ok=False)
    publish(
        out / "evaluation.json",
        dict(forecast_id=uid, symbol=symbol, targets=info["targets"], points=points),
    )
    summary = [
        f"# {info['model']} · {symbol} · M15",
        "",
        f"Прогноз {uid} · обучение {info['id']} · [{start}, {end}) МСК · разведочный",
        "",
        f"Прогнозов {len(rows)} на {len(bars)} свечах. Прогрев {metrics['warmup']}, пропуски и перерывы {metrics['gap']}.",
        "",
        "| Задача | Оценено | Ошибка | Ориентир | Мин. | Макс. | Среднее | Ст. откл. |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, count, score, base in [
        ("p_buy", "scored_buy", "brier", "reference_brier"),
        ("next_bps", "scored_next", "mae_bps", "zero_mae_bps"),
    ]:
        values = [
            metrics.get(score),
            metrics.get(base),
            *metrics["distribution"][name].values(),
        ]
        summary.append(
            f"| {name} | {metrics[count]} | "
            + " | ".join("—" if v is None else f"{v:.7g}" for v in values)
            + " |"
        )
    summary.append(
        "\nBrier сравниваем с частотой на обучении, MAE в б.п. с нулевой доходностью. Разброс рассчитан по всем прогнозам."
    )
    for name, stats in metrics["distribution"].items():
        if len(rows) > 1 and stats["min"] == stats["max"]:
            warning = f"Внимание. Все {len(rows)} прогнозов {name} одинаковы."
            summary.append(warning)
            print(warning)
    info["settings_sha256"] = digest(info)
    (out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    publish(
        out / "forecast.json",
        dict(
            symbol=symbol,
            timeframe="M15",
            source="Finam CSV" if path else "Finam DB",
            settings=info,
            candles=[candle_row(b) for b in bars],
            forecasts=rows,
        ),
    )
    return out / "forecast.json"
