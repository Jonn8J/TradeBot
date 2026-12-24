"""B01. Один запуск на алгоритм и шаг, отдельное обучение каждой цели."""

import hashlib
import json
import platform
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import numpy as np
import yaml
from filelock import FileLock

from datasets.features import FeatureConfig
from datasets.prepare import Plan, load_period, training_fold
from datasets.sber_m15 import Study, bounds
from datasets.targets import labels, target_spec
from models.baseline.train import (
    ACCEPTANCE,
    FEE,
    ROUNDTRIP,
    SLIP,
    code_version,
)
from models.training.catalog import (
    ALGORITHMS,
    TASKS,
    adapter,
    estimates,
    parameters,
    weight_names,
)
from research.rolling_exit import buy_threshold, is_entry_time


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hash(algorithm):
    """HEAD и флаг dirty не отличают две разные незакоммиченные правки."""
    backend = Path(__file__).resolve().parents[2]
    paths = [
        "datasets/prepare.py",
        "datasets/features.py",
        "datasets/targets/__init__.py",
        "datasets/sber_m15.py",
        "tradebot/candles.py",
        "research/rolling_exit.py",
        "models/baseline/train.py",
        "models/training/run.py",
        "models/training/catalog.py",
        "models/hourly_forecast.py",
        f"models/{algorithm}/model.py",
    ]
    if algorithm == "lstm":
        paths.extend(
            [
                "models/lstm/train.py",
                "models/training/pytorch.py",
                "models/torch_forecast.py",
            ]
        )
    return digest({p: (backend / p).read_text(encoding="utf-8") for p in paths})


def unpack(data):
    return Plan(
        **{
            **data,
            "study": Study(data["study"]["symbol"], tuple(data["study"]["dates"])),
            "features": FeatureConfig(**data["features"]),
        }
    )


def publish(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temp.replace(path)


def fit(plan, path, folder: Path, algorithm, overrides=None, *, resume=False):
    """Только обучение и валидация. На вход подаётся план одного шага."""
    started = perf_counter()
    if plan.step_months is not None:
        raise ValueError("Разверните walk-forward в отдельные шаги.")
    if resume and algorithm != "lstm":
        raise ValueError("Возобновить можно только обучение LSTM.")
    params = parameters(algorithm, overrides)
    dates = plan.study.dates
    begin, _, cutoff, _ = bounds(*dates)
    bars = load_period(plan, path, begin, cutoff)
    fold = training_fold(plan, bars, dates)
    train, valid = fold.samples["train"], fold.samples["validation"]
    library = "torch" if algorithm == "lstm" else "lightgbm"
    config = dict(
        algorithm=algorithm,
        parameters=params,
        plan=asdict(plan),
        source="Finam CSV" if path else "Finam DB",
        history_sha256=fold.history_hash,
        history_count=len(bars),
        scaler=fold.scaler,
        targets={k: target_spec(k, ROUNDTRIP) for k in TASKS},
        versions={
            "python": platform.python_version(),
            "numpy": np.__version__,
            library: version(library),
        },
        training_code=code_version(),
        training_source_sha256=source_hash(algorithm),
    )
    if not resume:
        folder.mkdir(parents=True, exist_ok=False)
    elif not (folder / "run.json").is_file():
        raise ValueError("Нет незавершённого запуска.")
    with FileLock(str(folder / ".training.lock"), timeout=0):
        manifest = folder / "run.json"
        if (folder / "model.json").exists():
            raise ValueError("Обучение уже завершено.")
        if resume:
            saved = json.loads(manifest.read_bytes())
            if (
                digest(config) != saved["signature"]
                or digest(saved["config"]) != saved["signature"]
            ):
                raise ValueError(
                    "Изменились данные, настройки, версия кода или окружение."
                )
            uid = saved["id"]
        else:
            uid = uuid4().hex
            (folder / "config.yaml").write_text(
                yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            publish(manifest, dict(id=uid, config=config, signature=digest(config)))
        info = dict(
            **config,
            id=uid,
            model_version=1,
            model=ALGORITHMS[algorithm],
            symbol=plan.study.symbol,
            timeframe="M15",
            dates_msk_end_exclusive=dates,
            features=plan.features.names,
            preprocessing=plan.features.scaling + " / float32",
            lookback=plan.lookback,
            roundtrip_bps=ROUNDTRIP,
            fee_bps=FEE,
            slippage_bps=SLIP,
            acceptance=ACCEPTANCE,
            entry_msk=["10:00", "17:00"],
            tasks={},
            control_x=valid.x[0].tolist(),
        )
        report = [
            f"# {info['model']} · {plan.study.symbol} · M15",
            "",
            f"ID {uid}",
            "",
            f"Обучение [{dates[0]}, {dates[1]}), валидация [{dates[1]}, {dates[2]}). Время МСК.",
            "",
        ]
        for name, horizon in TASKS.items():
            task_dir = folder / name
            task_dir.mkdir(exist_ok=resume)
            ti, vi = train.eligible[horizon], valid.eligible[horizon]
            y = labels(train, name, ROUNDTRIP)
            print(
                f"{info['model']} · {name} · обучение {len(ti)} · валидация {len(vi)}",
                flush=True,
            )
            selected = adapter(algorithm).fit(
                train.x[ti],
                y,
                valid.x[vi],
                labels(valid, name, ROUNDTRIP),
                params,
                name=name,
                folder=task_dir,
                signature=digest([uid, config, name]),
                resume=resume,
            )
            scores = estimates(algorithm, valid.x, params, name, task_dir)
            if np.ptp(scores) == 0:
                warning = f"Внимание. На валидации {name} постоянен ({scores[0]:.8g})."
                report.append(warning)
                print(warning, flush=True)
            if name == "p_buy":
                entry_scores = np.array(
                    [
                        p
                        for at, p in zip(valid.decisions, scores, strict=True)
                        if is_entry_time(at)
                    ]
                )
                threshold = buy_threshold(entry_scores, ACCEPTANCE)
                info["entry_threshold"] = threshold
                passed = int((entry_scores >= threshold).sum())
                ties = int((entry_scores == threshold).sum())
                report.append(
                    f"Порог BUY на валидации {threshold:.9g}. Прошли {passed} из {len(entry_scores)}, равны порогу {ties}."
                )
                if passed > np.ceil(len(entry_scores) * ACCEPTANCE):
                    warning = "Внимание. Из-за равных оценок порог BUY пропускает больше заданной доли."
                    report.append(warning)
                    print(warning, flush=True)
                info["train_frequency"] = float(y.mean(dtype=np.float64))
            best, last = weight_names(algorithm)
            task = dict(
                **selected,
                horizon=horizon,
                train_count=len(ti),
                valid_count=len(vi),
                control_y=float(scores[0]),
                sha256=checksum(task_dir / best),
                last_sha256=checksum(task_dir / last),
                weights_bytes=sum((task_dir / f).stat().st_size for f in (best, last)),
            )
            info["tasks"][name] = task
            step = task.get("best_epoch", task.get("best_iteration"))
            metric = "Log loss" if name == "p_buy" else "MSE, б.п.²"
            report.append(
                f"- {name} · {metric} · шаг {step} из {len(task['history'])} · валидация {task['history'][step - 1]['validation']:.8g} · веса {task['weights_bytes']} байт"
            )
        info["fit_seconds"] = perf_counter() - started
        info["resumed"] = resume
        report.extend(
            [
                "",
                f"Последний запуск B01 занял {info['fit_seconds']:.2f} с. Возобновление — {'да' if resume else 'нет'}.",
            ]
        )
        (folder / "summary.md").write_text("\n".join(report) + "\n", encoding="utf-8")
        publish(folder / "metrics.json", info["tasks"])
        info["model_sha256"] = digest(info)
        publish(folder / "model.json", info)
        return info


def single(plan, dates):
    return replace(
        plan, study=Study(plan.study.symbol, dates), step_months=None, rolling=False
    )
