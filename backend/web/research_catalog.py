"""Локальный B01–B03. Читаем только известные артефакты, без загрузки весов в модель."""

import hashlib
import json
import math
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock

from results.packages import (
    _decode,
    _files,
    _manifest,
    _validate_settings,
    read_comparison,
)
from tradebot.candles import M15, Candle, validate_order

_BAD = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    ArithmeticError,
    RecursionError,
)
_LIMIT = 64 * 1024 * 1024
_TASKS = ("p_buy", "next_bps")
_FILES = {
    "train": ("run.json", "model.json", "metrics.json", "config.yaml", "summary.md"),
    "forecast": ("forecast.json", "evaluation.json", "summary.md"),
    "simulation": ("manifest.json", "comparison.json"),
}


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _windows_locked(path):
    """WindowsFileLock эксклюзивно блокирует первый байт, в том числе у пустого файла."""
    import ctypes as ct
    from ctypes import wintypes as w

    win = ct.WinDLL("kernel32", use_last_error=True)
    open_file = win.CreateFileW
    open_file.argtypes = [
        w.LPCWSTR,
        w.DWORD,
        w.DWORD,
        w.LPVOID,
        w.DWORD,
        w.DWORD,
        w.HANDLE,
    ]
    open_file.restype = w.HANDLE
    read = win.ReadFile
    read.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ct.POINTER(w.DWORD), w.LPVOID]
    read.restype = w.BOOL
    win.CloseHandle.argtypes = [w.HANDLE]
    win.CloseHandle.restype = w.BOOL
    # GENERIC_READ, share read/write/delete (не мешать удалению владельцем),
    # OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT. Блокировку сами не берём.
    handle = open_file(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        return False
    try:
        count = w.DWORD()
        ok = read(handle, ct.create_string_buffer(1), 1, ct.byref(count), None)
        return not ok and ct.get_last_error() == 33  # ERROR_LOCK_VIOLATION
    finally:
        win.CloseHandle(handle)


def _training_locked(folder):
    path = folder / ".training.lock"
    try:
        if _linked(path) or not path.is_file():
            return False
        if sys.platform == "win32":
            return _windows_locked(path)
        if sys.platform == "linux":
            # UnixFileLock использует flock. Не захватывать даже разделяемую
            # блокировку: B01 с timeout=0 мог бы завершиться при старте.
            info = path.stat()
            name = (
                f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
            )
            with Path("/proc/locks").open(encoding="ascii") as locks:
                for line in locks:
                    fields = line.split()
                    if (
                        len(fields) >= 6
                        and fields[1:4] == ["FLOCK", "ADVISORY", "WRITE"]
                        and fields[5] == name
                    ):
                        return True
    except OSError:
        pass
    return False


def _activity(folder, item):
    """Снимок на момент запроса. Время файла не доказывает активность или номер эпохи."""
    names = ["run.json", "metrics.json"]
    for task in _TASKS:
        names.extend(
            f"{task}/{leaf}"
            for leaf in ("last.ckpt", "best.pt", "best.txt", "last.txt")
        )
    updates = {}
    for name in names:
        path = folder / name
        try:
            if not _linked(path.parent) and not path.is_symlink() and path.is_file():
                updates[name] = path.stat().st_mtime
        except OSError:
            continue
    if updates:
        last = max(updates, key=updates.get)
        item = dict(
            item,
            updated_at=datetime.fromtimestamp(updates[last], UTC).isoformat(),
            updated_artifact=last,
        )
    if _training_locked(folder) and not (folder / "model.json").exists():
        return dict(item, status="running")
    reason = "Нет итогового паспорта. Активность обучения не подтверждена."
    return dict(item, warnings=[*item["warnings"], reason])


def _folders(path):
    if path and not _linked(path) and path.is_dir():
        for folder in path.iterdir():
            if (
                not folder.name.startswith(".")
                and not _linked(folder)
                and folder.is_dir()
            ):
                yield folder


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Некорректный ID.")
    return value


def _digest(obj, compact=False):
    data = json.dumps(
        obj, sort_keys=True, allow_nan=False, separators=(",", ":") if compact else None
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
        raise ValueError("Недоступный файл.")
    raw = path.read_bytes()
    return _decode(raw), hashlib.sha256(raw).hexdigest()


def _check_forecast(doc, meta):
    """Проверка сохранённого B02 без импорта симулятора или расчёта прогнозов."""
    if (
        meta["symbol"] != doc["symbol"]
        or meta["timeframe"] != doc["timeframe"]
        or doc["timeframe"] != "M15"
    ):
        raise ValueError("Несовместимый источник.")
    version = meta.get("forecast_version")
    if version is not None and version not in (2, 3, 4):
        raise ValueError("Неизвестный формат прогнозов.")
    if version == 4 or "settings_sha256" in meta:
        if (
            _digest({k: v for k, v in meta.items() if k != "settings_sha256"})
            != meta["settings_sha256"]
        ):
            raise ValueError("Настройки изменились.")
    if version or "forecasts_sha256" in meta:
        if _digest(doc["forecasts"], compact=True) != meta["forecasts_sha256"]:
            raise ValueError("Прогнозы изменились.")
    bars, index = [], {}
    fingerprint = hashlib.sha256()
    for row in doc["candles"]:
        at = datetime.fromisoformat(row["at"])
        if at.tzinfo is None or at.minute % 15:
            raise ValueError("Нарушена сетка M15.")
        values = [row[k] for k in ("open", "high", "low", "close", "volume")]
        if any(type(x) not in (float, int) or not math.isfinite(x) for x in values):
            raise ValueError("Некорректная свеча.")
        prices = [Decimal(str(x)) for x in values]
        start = at.astimezone(UTC) - M15
        index[row["at"]] = len(bars)
        bars.append(Candle(start, *prices))
        parts = [start.isoformat(), *(str(x.normalize()) for x in prices)]
        fingerprint.update((",".join(parts) + "\n").encode("ascii"))
    validate_order(bars)
    if not bars or fingerprint.hexdigest() != meta["test_sha256"]:
        raise ValueError("Свечи изменились.")
    if len(doc["forecasts"]) != meta["metrics"]["decisions"]:
        raise ValueError("Неполный ряд прогнозов.")
    previous = -1
    for row in doc["forecasts"]:
        pos = index[row["at"]]
        if pos <= previous or set(row) != {"at", "p_buy", "next_bps"}:
            raise ValueError("Некорректное время или состав прогноза.")
        if (
            type(row["p_buy"]) not in (float, int)
            or not 0 <= row["p_buy"] <= 1
            or type(row["next_bps"]) not in (float, int)
            or not math.isfinite(row["next_bps"])
        ):
            raise ValueError("Некорректный прогноз.")
        previous = pos


def _safe_info(obj):
    """Технические параметры без путей машины, приватных ключей и массивов входов."""
    if isinstance(obj, dict):
        return {
            k: _safe_info(v)
            for k, v in obj.items()
            if not re.search(
                r"[\\/]|path|password|secret|token|key|url|dsn|credential|control_x",
                k,
                re.I,
            )
        }
    if isinstance(obj, list):
        return [_safe_info(v) for v in obj[:256]]
    if isinstance(obj, str) and re.search(r"[\\]|://|(^|\s)/\w|\w:/", obj):
        return "Скрыто"
    return obj


def _package_summary(folder):
    """При индексации проверяем паспорт и SHA. Все временные ряды проверит read_comparison при открытии."""
    files = _files(folder)
    body = files["comparison.json"]
    manifest = _decode(files["manifest.json"])
    doc = json.loads(body)
    if manifest != _manifest(doc, body):
        raise ValueError("Повреждённый пакет.")
    _identifier(doc["id"])
    datetime.fromisoformat(doc["created_at"])
    settings = doc.get("settings", {})
    # Не передавать браузеру непроверенные настройки даже в краткой записи.
    _validate_settings(_decode(json.dumps(settings, allow_nan=False).encode()))
    if not isinstance(doc["runs"], list) or len(doc["runs"]) < 2:
        raise ValueError("Нет вариантов сравнения.")
    return doc


def _load(kind, folder, *, summary=False):
    """Возвращает сводку и материал одного прогона. Повторно ID из папки не выводим."""
    warnings = []
    status = "completed"
    forecast_id = training_id = parent = digest = label = None
    if kind == "simulation":
        doc = _package_summary(folder) if summary else read_comparison(folder)
        uid = doc["id"]
        meta = doc.get("settings", {}).get("model", {})
        digest = doc.get("settings", {}).get("forecast_sha256")
        number, sep, _ = folder.name.partition("_")
        if sep and number.isdecimal() and len(number) <= 12:
            label = number
    elif kind == "forecast":
        doc, digest = _read(folder / "forecast.json")
        meta = doc["settings"]
        _validate_settings({"model": meta})
        _check_forecast(doc, meta)
        uid = _identifier(meta["forecast_id"]) if "forecast_id" in meta else digest
        if "forecast_version" in meta and "forecast_id" not in meta:
            raise ValueError("Не указан ID прогноза.")
        if uid == digest:
            warnings.append(
                "Старый формат без ID прогноза. Используется SHA-256 файла."
            )
        parent = "train:" + _identifier(meta["id"])
    else:
        doc = {}
        if (folder / "model.json").is_file():
            meta, _ = _read(folder / "model.json")
            if "model_version" in meta or "model_sha256" in meta:
                checksum = meta.pop("model_sha256")
                if meta["model_version"] != 1 or checksum != _digest(meta):
                    raise ValueError("Изменён паспорт обучения.")
            _validate_settings({"model": meta})
            uid = _identifier(meta["id"])
        else:
            manifest, _ = _read(folder / "run.json")
            uid = _identifier(manifest["id"])
            meta = manifest["config"]
            if _digest(meta) != manifest["signature"]:
                raise ValueError("Изменены настройки обучения.")
            status = "unknown"

    if meta.get("id"):
        training_id = _identifier(meta["id"])
    if kind == "train":
        training_id = uid
    elif kind == "forecast":
        forecast_id = uid
    elif meta.get("forecast_id"):
        forecast_id = _identifier(meta["forecast_id"])
    elif isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest):
        forecast_id = digest
    if kind == "simulation" and forecast_id:
        parent = "forecast:" + forecast_id

    study = meta.get("plan", {}).get("study", {})
    params = meta.get("parameters", {})
    metrics = {
        k: v for k, v in meta.get("metrics", {}).items() if type(v) in (float, int)
    }
    if kind == "train":
        metrics.update(
            {k: meta[k] for k in ("fit_seconds", "history_count") if k in meta}
        )
    elif kind == "forecast" and "predict_seconds" in meta:
        metrics["predict_seconds"] = meta["predict_seconds"]
    for name in _TASKS:
        stats = meta.get("metrics", {}).get("distribution", {}).get(name)
        if stats and metrics.get("decisions", 0) > 1 and stats["min"] == stats["max"]:
            warnings.append(f"Все прогнозы {name} одинаковы.")
    model = meta.get("model") or {"lstm": "LSTM", "lightgbm": "LightGBM"}.get(
        meta.get("algorithm")
    )
    scaling = meta.get("scaler", {}).get("scaling")
    if scaling is None and meta.get("preprocessing", "").startswith("identity"):
        scaling = "none"
    symbol = doc.get("symbol") or meta.get("symbol") or study.get("symbol")
    if not isinstance(symbol, str) or not re.fullmatch(
        r"[A-Za-z0-9_.@-]{1,48}", symbol
    ):
        raise ValueError("Некорректный инструмент.")
    variants = [run["name"] for run in doc.get("runs", [])]
    if not all(isinstance(v, str) for v in variants):
        raise ValueError("Некорректные варианты.")
    item = _safe_info(
        dict(
            id=uid,
            type=kind,
            algorithm=model,
            label=label,
            symbol=symbol,
            training_symbol=meta.get("training_symbol", symbol),
            timeframe=doc.get("timeframe", meta.get("timeframe", "M15")),
            source=doc.get("source", meta.get("source")),
            scaling=scaling,
            status=status,
            research_status=meta.get("status"),
            created_at=doc.get("created_at", meta.get("created_at")),
            dates=meta.get("dates_msk_end_exclusive", study.get("dates", [])),
            validation_end=meta.get("validation_end_msk_exclusive"),
            variants=variants,
            features=meta.get("features", meta.get("scaler", {}).get("names", [])),
            lookback=meta.get("lookback", meta.get("plan", {}).get("lookback")),
            seed=params.get("seed"),
            entry_threshold=meta.get("entry_threshold"),
            parent=parent,
            training_id=training_id,
            forecast_id=forecast_id,
            history_sha256=meta.get("history_sha256"),
            test_sha256=meta.get("test_sha256"),
            forecast_sha256=digest,
            metrics=metrics,
            warnings=warnings,
        )
    )
    item["key"] = f"{kind}:{uid}"
    return item, meta, doc


def _inventory(folder, kind, meta):
    names = list(_FILES[kind])
    checks = []
    if kind == "train":
        for task in _TASKS:
            record = meta.get("tasks", {}).get(task, {})
            if "model_version" not in meta and "id" in meta:
                weights = {f"{task}.txt": "sha256"}
            else:
                best, last = (
                    ("best.pt", "last.ckpt")
                    if meta.get("algorithm") == "lstm"
                    else ("best.txt", "last.txt")
                )
                weights = {f"{task}/{best}": "sha256", f"{task}/{last}": "last_sha256"}
            for rel, field in weights.items():
                names.append(rel)
                expected = record.get(field)
                if not expected:
                    continue
                path = folder / rel
                value = "Файл недоступен"
                if (
                    not _linked(path.parent)
                    and not path.is_symlink()
                    and path.is_file()
                ):
                    with path.open("rb") as stream:
                        ok = (
                            hashlib.file_digest(stream, "sha256").hexdigest()
                            == expected
                        )
                    value = "Совпадает" if ok else "Не совпадает"
                checks.append({"label": f"SHA-256 · {rel}", "value": value})
    files = []
    for name in names:
        path = folder / name
        if not _linked(path.parent) and not path.is_symlink() and path.is_file():
            files.append({"name": name, "size": path.stat().st_size})
    return files, checks


@dataclass(frozen=True)
class _Record:
    folder: Path
    item: dict
    stamp: tuple


class ResearchCatalog:
    """Добавляем B01 и B02 только из явно указанного каталога. Никаких путей из URL."""

    def __init__(self, comparisons: Path, *, training: Path | None = None):
        self.comparisons = comparisons
        self.training = training
        self._lock = Lock()
        self._records = None

    def _sources(self):
        for folder in _folders(self.training):
            if (folder / "model.json").exists() or (folder / "run.json").exists():
                yield "train", folder
            if (folder / "forecast.json").exists():
                yield "forecast", folder
            for child in _folders(folder / "forecasts"):
                if (child / "forecast.json").exists():
                    yield "forecast", child
        for folder in _folders(self.comparisons):
            if (folder / "manifest.json").exists():
                yield "simulation", folder

    def _stamp(self, kind, folder):
        root = self.comparisons if kind == "simulation" else self.training
        for path in (folder, *folder.parents):
            if _linked(path):
                raise ValueError("Ссылка на каталог.")
            if path == root:
                break
        else:
            raise ValueError("Вне хранилища.")
        names = _FILES[kind][: 2 if kind == "simulation" else 1]
        if kind == "train" and (folder / "model.json").exists():
            names = ("model.json",)
        stamp = []
        for name in names:
            path = folder / name
            if path.is_symlink():
                raise ValueError("Ссылка на файл.")
            stat = path.stat()
            stamp.append((name, stat.st_mtime_ns, stat.st_size, stat.st_ino))
        return tuple(stamp)

    def listing(self):
        with self._lock:
            cache = {
                (r.item["type"], r.folder): r for r in (self._records or {}).values()
            }
            found, warnings = [], []
            for kind, folder in self._sources():
                try:
                    stamp = self._stamp(kind, folder)
                    record = cache.get((kind, folder))
                    if not record or record.stamp != stamp:
                        item = _load(kind, folder, summary=True)[0]
                        record = _Record(folder, item, stamp)
                    found.append(record)
                except _BAD:
                    warnings.append(
                        f"Не удалось прочитать запись {kind}. Проверьте файлы."
                    )
            counts = Counter(r.item["key"] for r in found)
            for key, count in counts.items():
                if count > 1:
                    warnings.append(f"Конфликт ID {key}. Исключено записей: {count}.")
            records = {r.item["key"]: r for r in found if counts[r.item["key"]] == 1}
            self._records = records
            return {
                "items": [self._linked_item(r.item, records) for r in records.values()],
                "warnings": warnings,
            }

    @staticmethod
    def _linked_item(item, records):
        if item["type"] == "train" and item["status"] == "unknown":
            return _activity(records[item["key"]].folder, item)
        parent = item["parent"]
        if parent:
            reason = None
            if parent not in records:
                reason = "Родительский запуск недоступен в этом каталоге."
            else:
                source = records[parent].item
                fields = [
                    "training_id",
                    "history_sha256",
                    "training_symbol",
                    "algorithm",
                ]
                if item["type"] == "simulation":
                    fields.extend(("forecast_sha256", "symbol", "timeframe"))
                if any(item[field] != source[field] for field in fields):
                    reason = "Связь с исходным запуском не подтверждена."
            if reason:
                return dict(item, parent=None, warnings=[*item["warnings"], reason])
        return item

    def _open(self, key):
        if self._records is None:
            self.listing()
        records = self._records
        record = records[key]
        kind = record.item["type"]
        try:
            if record.stamp != self._stamp(kind, record.folder):
                raise ValueError("Изменился состав каталога.")
            item, meta, doc = _load(kind, record.folder)
            if item != record.item:
                raise ValueError("Изменился результат.")
        except _BAD as exc:
            raise ValueError("Результат недоступен. Обновите каталог.") from exc
        return self._linked_item(item, records), meta, doc, record.folder

    def detail(self, key):
        item, meta, doc, folder = self._open(key)
        kind = item["type"]
        files, checks = _inventory(folder, kind, meta)
        fields = (
            "id",
            "model",
            "model_version",
            "algorithm",
            "parameters",
            "plan",
            "symbol",
            "timeframe",
            "training_symbol",
            "dates_msk_end_exclusive",
            "validation_end_msk_exclusive",
            "source",
            "features",
            "lookback",
            "preprocessing",
            "scaler",
            "targets",
            "history_count",
            "train_frequency",
            "entry_threshold",
            "roundtrip_bps",
            "fee_bps",
            "slippage_bps",
            "acceptance",
            "entry_msk",
            "versions",
            "training_code",
            "training_source_sha256",
            "history_sha256",
            "test_sha256",
            "forecast_version",
            "forecast_id",
            "forecast_code",
            "prediction_history_sha256",
            "forecasts_sha256",
            "settings_sha256",
            "status",
            "fit_seconds",
            "resumed",
            "predict_seconds",
        )
        params = {k: meta[k] for k in fields if k in meta}
        if kind == "simulation":
            params["execution"] = doc.get("settings", {}).get("execution", {})
            results = {r["name"]: r["metrics"] for r in doc["runs"]}
            checks.append({"label": "SHA-256 пакета", "value": "Совпадает"})
        elif kind == "forecast":
            results = meta["metrics"]
            checks.append({"label": "SHA-256 свечей", "value": "Совпадает"})
            checks.append(
                {
                    "label": "SHA-256 прогнозов",
                    "value": "Совпадает"
                    if "forecasts_sha256" in meta
                    else "Нет суммы в старом формате",
                }
            )
        else:
            results = meta.get("tasks", {})
            if "model_version" in meta:
                checks.append({"label": "SHA-256 паспорта", "value": "Совпадает"})
        return dict(
            item=item,
            parameters=_safe_info(params),
            files=files,
            checks=checks,
            results=_safe_info(results),
        )

    def data(self, key):
        item, meta, doc, _ = self._open(key)
        fields = (
            "source",
            "dates",
            "features",
            "lookback",
            "entry_threshold",
            "metrics",
            "timeframe",
            "symbol",
        )
        return dict(
            item=item,
            **{k: item[k] for k in fields},
            scaler=_safe_info(meta.get("scaler", {})),
            validation_end_msk_exclusive=item["validation_end"],
            candles=[
                {k: row[k] for k in ("at", "open", "high", "low", "close", "volume")}
                for row in doc.get("candles", [])
            ],
            forecasts=[
                {k: row[k] for k in ("at", "p_buy", "next_bps")}
                for row in doc.get("forecasts", [])
            ],
        )
