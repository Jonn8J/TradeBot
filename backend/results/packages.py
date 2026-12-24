"""Переносимые пакеты просмотра. SHA-256 выявляет повреждение, но не подтверждает авторство."""

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

# Два обычных файла, без загрузки кода, весов и настроек машины.
LIMITS = {"manifest.json": 16 * 1024, "comparison.json": 64 * 1024 * 1024}
HEADER = ("id", "title", "symbol", "timeframe", "created_at")
PRIVATE = {"password", "token", "secret", "api_key", "access_token", "database_url",
           "tradebot_finam_secret", "tradebot_database_url"}


def _encode(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _decode(raw: bytes) -> dict:
    def unique_fields(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs) or PRIVATE.intersection(k.lower() for k in obj):
            raise ValueError("Повторяющееся или приватное поле в пакете.")
        return obj

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Недопустимое число в пакете.")
        return number

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields,
                          parse_constant=finite, parse_float=finite)
    except RecursionError as exc:
        raise ValueError("Слишком глубокая структура пакета.") from exc
    if not isinstance(data, dict):
        raise ValueError("Ожидался объект JSON.")
    return data


def _object(parent, key):
    """Старые пакеты могут не содержать часть настроек."""
    obj = parent.get(key, {})
    if not isinstance(obj, dict):
        raise ValueError(f"В поле {key} ожидается объект.")
    return obj


def _numbers(row, names, nullable=()):
    # В браузере строки, bool и слишком большие целые не являются конечными числами.
    for name in names:
        if name not in row:
            continue
        value = row[name]
        if value is None and name in nullable:
            continue
        try:
            if type(value) in (int, float) and math.isfinite(value):
                continue
        except OverflowError:
            pass
        raise ValueError(f"В поле {name} ожидается конечное число.")


def _validate_training(task):
    _numbers(task, ("best_iteration", "best_epoch", "horizon", "train_count", "valid_count"))
    if "history" not in task:
        return  # В прежних пакетах есть только выбранная итерация.
    history = task["history"]
    if not isinstance(history, list) or not history:
        raise ValueError("В history ожидается непустая история обучения.")
    keys = task.keys() & {"best_epoch", "best_iteration"}
    if len(keys) != 1:
        raise ValueError("Укажите либо best_epoch, либо best_iteration.")
    key = keys.pop()
    if type(task[key]) is not int or not 1 <= task[key] <= len(history):
        raise ValueError(f"{key} вне диапазона истории обучения.")
    for step in history:
        if not isinstance(step, dict) or not {"train", "validation"} <= step.keys():
            raise ValueError("В history нужны ошибки train и validation на каждом шаге.")
        _numbers(step, ("train", "validation"))


def _validate_settings(settings):
    _numbers(settings, ("buy_target_bps", "entry_threshold"))
    execution = _object(settings, "execution")
    _numbers(execution, ("initial_cash", "commission_bps", "slippage_bps", "lot_size"),
             ("commission_bps",))
    model = _object(settings, "model")
    _numbers(model, ("lookback", "entry_threshold", "roundtrip_bps", "fee_bps",
                     "slippage_bps", "fit_seconds", "predict_seconds", "history_count",
                     "train_frequency", "acceptance"))
    metrics = _object(model, "metrics")
    _numbers(metrics, (
        "mae_bps", "zero_mae_bps", "brier", "reference_brier",
        "bars", "decisions", "scored_buy", "scored_next", "warmup", "gap", "unscored_buy", "unscored_next",
    ))
    features = model.get("features", [])
    if not isinstance(features, list) or not all(isinstance(s, str) for s in features):
        raise ValueError("В поле features ожидается список названий признаков.")
    tasks = _object(model, "tasks")
    distribution = _object(metrics, "distribution")
    for name in ("p_buy", "next_bps"):
        _validate_training(_object(tasks, name))
        if name in distribution:
            stats = _object(distribution, name)
            fields = {"min", "max", "mean", "std"}
            if not fields <= stats.keys():
                raise ValueError(f"Неполная статистика distribution для {name}.")
            _numbers(stats, fields)
            if stats["min"] > stats["max"] or stats["std"] < 0:
                raise ValueError(f"Неверный диапазон или std для {name}.")


def _validate(data: dict) -> None:
    if not all(isinstance(data.get(key), str) and data[key].strip() for key in HEADER):
        raise ValueError("Неполное описание сравнения.")
    if not re.fullmatch("[0-9a-f]{32}", data["id"]):
        raise ValueError("Ожидался ID сравнения в формате UUID hex.")
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,48}", data["symbol"]) or not re.fullmatch(
        "[A-Za-z0-9]{1,10}", data["timeframe"]
    ):
        raise ValueError("Недопустимый инструмент или таймфрейм.")
    datetime.fromisoformat(data["created_at"])
    _validate_settings(_object(data, "settings"))

    # Выход в точности на закрытии M15: при разрыве не смещаем метку вправо.
    def timestamps(rows, required):
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and required <= row.keys()
            and isinstance(row.get("at"), str) for row in rows
        ):
            raise ValueError("Неполные строки временного ряда.")
        times = [row["at"] for row in rows]
        instants = [datetime.fromisoformat(at) for at in times]
        if any(t.tzinfo is None for t in instants) or instants != sorted(set(instants)):
            raise ValueError("Нужны уникальные метки с часовым поясом по возрастанию.")
        return times

    bars = timestamps(data.get("candles"), {"open", "high", "low", "close", "volume"})
    predictions = timestamps(data.get("forecasts"), {"p_buy", "next_bps"})
    for row in data["candles"]:
        _numbers(row, ("open", "high", "low", "close", "volume"))
    for row in data["forecasts"]:
        _numbers(row, ("p_buy", "next_bps"))
    if not bars or not set(predictions).issubset(bars):
        raise ValueError("Не все прогнозы имеют соответствующую свечу.")
    runs = data.get("runs")
    if not isinstance(runs, list) or len(runs) < 2:
        raise ValueError("Нужны как минимум два прогона для сравнения.")
    for run in runs:
        if not (isinstance(run, dict) and run.get("name") and isinstance(run.get("metrics"), dict)):
            raise ValueError("Отсутствует описание прогона.")
        _numbers(run["metrics"], (
            "ending_equity", "ending_shares", "return_percent", "max_drawdown_percent",
            "turnover", "closed_trades", "technical_closes", "skipped", "invested_bars",
            "account_fees_paid", "commission_paid", "slippage_paid",
        ))
        _numbers(_object(run, "settings"), ("buffer_bps",), ("buffer_bps",))
        if timestamps(run.get("decisions"), {"action", "signal", "equity"}) != bars:
            raise ValueError("Решения не совпадают со свечами.")
        for row in run["decisions"]:
            _numbers(row, ("cash", "equity", "quantity", "price", "pnl", "commission",
                           "slippage", "shares", "account_fee", "refund"), ("price", "pnl"))


def _manifest(data: dict, body: bytes) -> dict:
    return {key: data[key] for key in HEADER} | {
        "version": 1, "sha256": hashlib.sha256(body).hexdigest(),
    }


def _verified(files: dict[str, bytes]) -> dict:
    meta = _decode(files["manifest.json"])
    body = files["comparison.json"]
    if meta.get("sha256") != hashlib.sha256(body).hexdigest():
        raise ValueError("Не совпадает SHA-256 сравнения.")
    data = _decode(body)
    _validate(data)
    if meta != _manifest(data, body):
        raise ValueError("Описание пакета расходится с данными или версия не поддерживается.")
    return data


def _files(folder: Path) -> dict[str, bytes]:
    result = {}
    for name, limit in LIMITS.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise ValueError(f"Файл {name} отсутствует, недопустим или слишком велик.")
        result[name] = path.read_bytes()
    return result


def read_comparison(folder: Path) -> dict:
    """Чтение работает без БД, библиотек обучения и сети."""
    return _verified(_files(folder))


def _publish(root: Path, files: dict[str, bytes]) -> Path:
    from filelock import FileLock

    if any(len(files[key]) > limit for key, limit in LIMITS.items()):
        raise ValueError("Превышен размер пакета просмотра.")
    data = _verified(files)
    root.mkdir(parents=True, exist_ok=True)
    # Номер папки локален. При повторном импорте ищем полный ID.
    with FileLock(root / ".publish.lock", timeout=30):
        number = 0
        for folder in root.iterdir():
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            prefix = folder.name.partition("_")[0]
            if len(prefix) <= 12 and prefix.isdecimal():
                number = max(number, int(prefix))
            # Папку могли переименовать при переносе. ID берём из манифеста.
            manifest = folder / "manifest.json"
            if folder.is_symlink() or folder.is_junction() or not manifest.is_file():
                continue
            if manifest.is_symlink() or manifest.stat().st_size > LIMITS["manifest.json"]:
                continue
            try:
                existing = _decode(manifest.read_bytes())
            except ValueError:
                continue
            if existing.get("id") == data["id"]:
                previous = _files(folder)
                _verified(previous)
                if previous["comparison.json"] != files["comparison.json"]:
                    raise ValueError(f"Конфликт ID {data['id']}. Прежний пакет сохранён.")
                return folder
        ticker = data["symbol"].split("@")[0]
        dest = root / f"{number + 1:03}_{ticker}_{data['timeframe']}_{data['id']}"
        # Готовой становится только целая папка на том же диске.
        with TemporaryDirectory(dir=root, prefix=".incoming-") as tmp:
            stage = Path(tmp) / "ready"
            stage.mkdir()
            for name, content in files.items():
                (stage / name).write_bytes(content)
            stage.rename(dest)
        return dest


def save_comparison(root: Path, data: dict) -> Path:
    """Сохранить одно сравнение с общим набором свечей и прогнозов."""
    _validate(data)
    body = _encode(data)
    return _publish(root, {"manifest.json": _encode(_manifest(data, body)),
                           "comparison.json": body})


def export_package(folder: Path, archive: Path) -> None:
    """Экспортирует только проверенные файлы просмотра. Не перезаписывает архив."""
    files = _files(folder)
    _verified(files)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=archive.parent, prefix=".export-") as tmp:
        path = Path(tmp) / "comparison.zip"
        with ZipFile(path, "w", ZIP_DEFLATED) as packet:
            for name, content in files.items():
                packet.writestr(name, content)
        if archive.exists():
            raise FileExistsError(archive)
        path.rename(archive)


def import_package(archive: Path, root: Path) -> Path:
    """Проверяет содержимое ZIP в памяти. Пути из архива не распаковываются."""
    if archive.stat().st_size > sum(LIMITS.values()) + 1024 * 1024:
        raise ValueError("Слишком большой архив.")
    try:
        with ZipFile(archive) as packet:
            if sorted(packet.namelist()) != sorted(LIMITS):
                raise ValueError("Недопустимый состав архива.")
            files = {}
            for name, limit in LIMITS.items():
                info = packet.getinfo(name)
                if (info.file_size > limit or info.flag_bits & 1
                        or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                        or info.orig_filename != name):
                    raise ValueError(f"Недопустимый файл {name}.")
                files[name] = packet.read(info)
    except BadZipFile as exc:
        raise ValueError("Повреждённый архив сравнения.") from exc
    return _publish(root, files)
