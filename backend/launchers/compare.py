"""PyCharm Run. Выберите готовый forecast.json, обучение здесь не вызывается."""

import argparse
import json
from pathlib import Path

from experiments.compare import DEFAULT_CONFIG, run
from launchers.storage import data_root
from results.packages import export_package, import_package


def choose(root):
    training = root / "training"
    files = sorted(
        [
            *training.glob("*/forecast.json"),
            *training.glob("*/forecasts/*/forecast.json"),
        ]
    )
    available = []
    for file in files:
        try:
            m = json.loads(file.read_bytes())["settings"]
            begin, validation, test, end = m["dates_msk_end_exclusive"]
            title = f"{m['model']} · {m['symbol']} {m['timeframe']}"
        except (ValueError, TypeError, KeyError, OSError) as exc:
            print(f"Пропущен неполный прогноз {file}: {exc}")
            continue
        available.append(file)
        print(f"{len(available)}. {title} · {file.parent.name}")
        print(
            f"   Обучение {m.get('training_symbol', m['symbol'])} [{begin}, {validation}), "
            f"проверка [{test}, {end}) · модель {m.get('id', '—')}"
        )
    if not available:
        raise SystemExit(f"Нет готовых прогнозов в {training}. Выполните B01 и B02.")
    if len(available) == 1:
        return available[0]
    choice = int(input("Номер прогноза: "))
    if not 1 <= choice <= len(available):
        raise ValueError("Неизвестный номер")
    return available[choice - 1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--forecast", type=Path)
    group.add_argument("--import-zip", type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--export", type=Path)
    parser.add_argument(
        "--lot-size", type=int, help="Акций в лоте для инструмента проверки"
    )
    args = parser.parse_args()
    args.root = args.root or data_root()
    root = args.root / "comparisons"
    if args.import_zip:
        folder = import_package(args.import_zip, root)
        print(folder)
    else:
        forecast = args.forecast or choose(args.root)
        if (
            not args.forecast
            and args.lot_size is None
            and args.config == DEFAULT_CONFIG
        ):
            symbol = json.loads(forecast.read_bytes())["symbol"]
            if symbol != "SBER@MISX":
                args.lot_size = int(input(f"Акций в лоте {symbol}: "))
        folder = run(forecast, root, args.config, lot_size=args.lot_size)
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        export_package(folder, args.export)
        print(args.export)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
