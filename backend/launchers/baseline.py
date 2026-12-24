"""B01 и B02. При запуске из IDE Enter оставляет предложенные настройки."""

import argparse
import json
import os
from pathlib import Path

from datasets.sber_m15 import DATES, SYMBOL, Study, bounds, checked_symbol, read_bars
from launchers.storage import data_root


def choose_model(root, requested=None):
    """Модель остаётся доступной после любого количества прогнозов."""
    models = []
    for path in sorted(root.glob("*/model.json")):
        if requested and path.parent.name != requested:
            continue
        try:
            meta = json.loads(path.read_bytes())
            if meta["model"] not in ("LightGBM", "LSTM") or meta["timeframe"] != "M15":
                continue
            study = Study(meta["symbol"], tuple(meta["dates_msk_end_exclusive"]))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            print(f"Пропущен паспорт {path}: {exc}")
            continue
        models.append((path.parent, study))
        a, b, c, _ = study.dates
        print(
            f"{len(models)}. {path.parent.name} · обучение {study.symbol} M15 "
            f"[{a}, {b}), валидация [{b}, {c})"
        )
    if not models:
        raise ValueError(f"В {root} нет подходящих моделей. Сначала выполните B01.")
    selection = int(input("Номер модели: ")) if len(models) > 1 else 1
    if not 1 <= selection <= len(models):
        raise ValueError("Нет такого номера")
    return models[selection - 1]


def train_common(args, root, base):
    from uuid import uuid4

    import yaml

    from launchers.prepare import DEFAULT, read_plan
    from models.training.run import fit, single, unpack

    if args.resume:
        if any((args.config, args.algorithm, args.params, args.symbol, args.dates)):
            raise ValueError(
                "Для возобновления используем зафиксированную конфигурацию."
            )
        if Path(args.resume).name != args.resume or args.resume in (".", ".."):
            raise ValueError("Нужно имя каталога внутри training.")
        folder = root / args.resume
        cfg = json.loads((folder / "run.json").read_bytes())["config"]
        plan = unpack(cfg["plan"])
        algorithm = cfg["algorithm"]
        params = cfg["parameters"]
        if not args.csv and cfg["source"] == "Finam DB":
            args.db = True
    else:
        from dataclasses import replace

        plan = read_plan(args.config or DEFAULT)
        if (
            args.symbol
            and checked_symbol(args.symbol) != plan.study.symbol
            and plan.breaks
        ):
            raise ValueError(
                "Для другой бумаги задайте собственный календарь перерывов."
            )
        if args.dates or args.symbol:
            plan = replace(
                plan,
                study=Study(
                    args.symbol or plan.study.symbol,
                    tuple(args.dates or plan.study.dates),
                ),
            )
        params = (
            yaml.safe_load(args.params.read_text(encoding="utf-8"))
            if args.params
            else None
        )
        algorithm = args.algorithm or "lightgbm"
    ticker = plan.study.symbol.split("@")[0]
    csv = os.getenv("TRADEBOT_SBER_CSV") if plan.study.symbol == SYMBOL else None
    path = (
        None
        if args.db
        else args.csv or (Path(csv) if csv else base / "history" / f"{ticker}_M15.csv")
    )
    for dates in plan.periods():
        if not args.resume:
            folder = root / f"{ticker}_M15_{algorithm}_{dates[2]}_{uuid4().hex[:10]}"
        print("B01", folder, flush=True)
        info = fit(
            single(plan, dates),
            path,
            folder,
            algorithm,
            params,
            resume=bool(args.resume),
        )
        print("Готово", info["id"], "Порог BUY", info["entry_threshold"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("train", "predict"), nargs="?")
    parser.add_argument("--model", help="Имя папки внутри training для B02")
    parser.add_argument(
        "--algorithm",
        choices=("lightgbm", "lstm", "baseline"),
        help="B01, baseline для контрольного запуска",
    )
    parser.add_argument("--config", type=Path, help="B01, план B00")
    parser.add_argument("--params", type=Path, help="B01, параметры модели YAML")
    parser.add_argument("--resume", help="B01, имя незавершённого запуска LSTM")
    parser.add_argument("--symbol", help="Тикер MISX")
    parser.add_argument(
        "--dates", nargs=4, help="B01: начало обучения, валидации, проверки и конец"
    )
    parser.add_argument(
        "--period", nargs=2, help="B02: начало проверки и исключённый конец по МСК"
    )
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--csv", type=Path)
    inputs.add_argument("--db", action="store_true")
    args = parser.parse_args()
    if args.step is None:
        choice = input(
            "1 — обучить B01, 2 — построить прогноз B02. Выберите действие: "
        ).strip()
        args.step = {"1": "train", "2": "predict"}.get(choice)
        if not args.step:
            parser.error("Введите номер действия 1 или 2.")
    training = args.step == "train"
    if training and (args.period or args.model) or not training and args.dates:
        parser.error("Для B01 используйте --dates, для B02 — --model и --period.")
    base = data_root()
    root = base / "training"
    if not training and any((args.algorithm, args.config, args.params, args.resume)):
        parser.error("Параметры обучения доступны только в B01.")
    if training and not any(
        (
            args.algorithm,
            args.resume,
            args.config,
            args.params,
            args.csv,
            args.db,
            args.dates,
            args.symbol,
            os.getenv("TRADEBOT_SBER_CSV"),
        )
    ):
        choice = (
            input(
                "B01 · 1 — LightGBM, 2 — LSTM, 3 — базовый вариант, 4 — возобновить LSTM [1]: "
            ).strip()
            or "1"
        )
        if choice == "4":
            args.resume = input("Имя папки незавершённого запуска в training: ").strip()
            if not args.resume:
                parser.error("Нужно имя папки.")
        elif choice in ("1", "2", "3"):
            args.algorithm = {"1": "lightgbm", "2": "lstm", "3": "baseline"}[choice]
            if choice != "3":
                cfg = input("План B00 [backend/datasets/m15.yaml]: ").strip().strip('"')
                if cfg:
                    args.config = Path(cfg)
                source = (
                    input("CSV или db для PostgreSQL [CSV из history]: ")
                    .strip()
                    .strip('"')
                )
                if source == "db":
                    args.db = True
                elif source:
                    args.csv = Path(source)
        else:
            parser.error("Нужен номер 1–4.")
    if training and (args.algorithm != "baseline" or args.resume):
        return train_common(args, root, base)
    if training and (args.config or args.params):
        parser.error("базовый вариант не принимает новые настройки.")
    if training:
        study = Study()
    else:
        folder, study = choose_model(root, args.model)

    # В консоли с указанным источником не требуем интерактивного ввода дат.
    interactive = not (
        args.model
        or args.db
        or args.csv
        or (
            os.getenv("TRADEBOT_SBER_CSV")
            and checked_symbol(args.symbol or study.symbol) == SYMBOL
        )
    )
    ticker = args.symbol
    if interactive and not ticker:
        tickers = sorted(f.name[:-8] for f in (base / "history").glob("*_M15.csv"))
        print("История M15 в CSV:", ", ".join(tickers) or "нет файлов")
        ticker = input(f"Тикер MISX [{study.symbol}]: ").strip()
    symbol = checked_symbol(ticker or study.symbol)
    default_dates = DATES if training else study.dates[2:]
    dates = args.dates if training else args.period
    if interactive and not dates:
        label = (
            "Обучение, валидация, проверка, конец"
            if training
            else "Начало и конец проверки"
        )
        dates = input(
            f"{label} через пробел (МСК, конец исключён) [{' '.join(default_dates)}]: "
        ).split()
    dates = tuple(dates or default_dates)
    if training:
        study = Study(symbol, dates)
        start, _, stop, _ = bounds(*dates)
    else:
        if len(dates) != 2:
            parser.error("Для проверки нужны две даты.")
        start, stop = study.test_period(*dates)

    short = symbol.split("@")[0]
    default = base / "history" / f"{short}_M15.csv"
    path = args.csv
    if not args.db and not path:
        source = os.getenv("TRADEBOT_SBER_CSV") if symbol == SYMBOL else None
        if interactive:
            source = (
                input(f"CSV или db для PostgreSQL [{default}]: ").strip().strip('"')
            )
        path = None if source == "db" else Path(source or default)
    if path and not path.is_file():
        parser.error(f"Нет файла {path}. Для демонстрации запустите B04.")
    if not training and "model_version" in json.loads(
        (folder / "model.json").read_bytes()
    ):
        from models.training.forecast import predict as common_predict

        print(
            "Сохранён прогноз:",
            common_predict(folder, path, symbol=symbol, start=dates[0], end=dates[1]),
        )
        return
    bars = read_bars(path, start, stop, symbol)
    label = "Finam DB" if path is None else "Finam CSV"
    if training:
        from models.baseline.train import fit

        root.mkdir(parents=True, exist_ok=True)
        numbers = [d.name.partition("_")[0] for d in root.iterdir()]
        number = max((int(n) for n in numbers if n.isdigit()), default=0) + 1
        folder = root / f"{number:03}_{short}_M15_LightGBM"
        print(
            f"Обучение {symbol} M15 [{dates[0]}, {dates[1]}), валидация до {dates[2]}"
        )
        model = fit(bars, folder, label, study)
        print("Сохранено:", folder, "Порог BUY:", model["entry_threshold"])
    else:
        from models.baseline.predict import predict

        print(f"Проверка {symbol} M15 [{dates[0]}, {dates[1]})")
        print(predict(bars, folder, label, symbol=symbol, start=dates[0], end=dates[1]))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
