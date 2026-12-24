"""B00. Проверка истории и подготовка выборок без обучения и сетевых запросов."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import yaml

from datasets.features import FeatureConfig
from datasets.prepare import Plan, load_history, prepare
from datasets.sber_m15 import Study
from launchers.storage import data_root
from tradebot.candles import MOSCOW

DEFAULT = Path(__file__).resolve().parents[1] / "datasets" / "m15.yaml"


def read_plan(path):
    cfg = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict):
        raise ValueError("Ожидается конфигурация YAML.")
    try:
        study = Study(cfg.pop("symbol"), tuple(cfg.pop("dates")))
        return Plan(study, FeatureConfig(**cfg.pop("features")), **cfg)
    except (TypeError, KeyError) as error:
        raise ValueError(f"Проверьте параметры YAML: {error}") from error


def describe(fold):
    result = {
        "dates": fold.dates,
        "history_sha256": fold.history_hash,
        "scaler": fold.scaler,
        "intervals": fold.issues,
        "sets": {},
    }
    for name, sample in fold.samples.items():
        result["sets"][name] = {
            **sample.counts,
            "shape": sample.x.shape,
            "first_close": sample.decisions[0].astimezone(MOSCOW).isoformat(),
            "last_close": sample.decisions[-1].astimezone(MOSCOW).isoformat(),
            "scored_1": len(sample.eligible[1]),
            "scored_4": len(sample.eligible[4]),
        }
    return result


def write_report(folder, plan, source, folds):
    lines = [
        f"# Подготовка {plan.study.symbol} · M15",
        "",
        f"Источник {source}. Время МСК, правая граница исключена. Признаки: {', '.join(plan.features.names)}.",
        f"Окно {plan.lookback}, прогрев {plan.features.warmup(plan.lookback, plan.warmup)}, шкала {plan.features.scaling}.",
        "",
        "Шкала рассчитывается только по уникальным строкам входных окон обучения.",
        "Цель 1 — доходность следующего закрытия. Для цели 4 сохранены доходности четырёх последующих закрытий относительно текущего.",
        "Для последних решений без полной цели прогноз возможен, оценка этой цели исключается.",
    ]
    for index, f in enumerate(folds, 1):
        a, b, c, d = f["dates"]
        lines.extend(
            [
                "",
                f"## Шаг {index} · проверка {c} — {d}",
                "",
                "| Выборка | Период | Свечей | Окон | Прогрев | Перерыв | Разрыв | Цель 1 | Цель 4 |",
                "|---|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for key, label, lo, hi in (
            ("train", "Обучение", a, b),
            ("validation", "Валидация", b, c),
            ("test", "Проверка", c, d),
        ):
            s = Counter(f["sets"][key])
            lines.append(
                f"| {label} | {lo} — {hi} | {s['bars']} | {s['ready']} | {s['warmup'] + s['history']} | {s['break']} | {s['gap'] + s['indicator_gap']} | {s['scored_1']} | {s['scored_4']} |"
            )
        issues = Counter(x["kind"] for x in f["intervals"])
        lines.extend(
            [
                "",
                f"Необъяснённых внутридневных интервалов: {issues['unresolved']}. Смен даты: {issues['day_change']}.",
                "Столбцы исключений считают окна. Отсутствие разрывов внутри дня не подтверждает полноту биржевого календаря.",
            ]
        )
        for issue in f["intervals"]:
            if issue["kind"] == "unresolved":
                lines.append(f"- Между началами свечей {issue['from']} и {issue['to']}")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (folder / "preparation.json").write_text(
        json.dumps(
            {"plan": asdict(plan), "source": source, "folds": folds},
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n".join(lines))
    print("Отчёт:", folder / "summary.md")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--csv", type=Path)
    group.add_argument("--db", action="store_true")
    args = parser.parse_args()
    plan = read_plan(args.config)
    root = data_root()
    ticker = plan.study.symbol.split("@")[0]
    path = None if args.db else args.csv or root / "history" / f"{ticker}_M15.csv"
    bars = load_history(plan, path)
    reports = [describe(f) for f in prepare(plan, bars)]
    stamp = datetime.now(MOSCOW).strftime("%Y%m%d_%H%M%S")
    folder = root / "preparations" / f"{stamp}_{ticker}_M15_{uuid4().hex[:6]}"
    write_report(folder, plan, "PostgreSQL" if path is None else "CSV", reports)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise SystemExit(str(exc)) from None
