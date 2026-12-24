"""Сравнить пороги по готовым прогнозам. Этот модуль никогда не запускает обучение."""

import hashlib
import json
import re
import warnings
from datetime import UTC, datetime
from decimal import Decimal
from math import isfinite
from pathlib import Path
from uuid import uuid4

import yaml

from results.packages import save_comparison
from simulation.engine import Rules, simulate
from strategies.next_close import Forecast, NextClose, buy_and_hold
from tradebot.candles import (
    M15,
    M15_LOOKBACK,
    MOSCOW,
    Candle,
    require_months,
    window_status,
)

DEFAULT_CONFIG = Path(__file__).with_name("exit_m15.yaml")


def number(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"Ожидалось конечное число, получено {value!r}")
    return Decimal(str(value))


def instant(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("Нужен часовой пояс")
    return at.astimezone(UTC)


def read_rules(config):
    expected = {
        "initial_cash",
        "lot_size",
        "commission_bps",
        "slippage_bps",
        "liquidate",
        "buffers_bps",
        "last_close",
        "period_end",
    }
    if not isinstance(config, dict) or set(config) != expected:
        raise ValueError("Сверьте поля настроек с exit_m15.yaml")
    buffers = config["buffers_bps"]
    if (
        not isinstance(buffers, list)
        or len(buffers) < 2
        or any(number(b) < 0 for b in buffers)
        or len(set(buffers)) != len(buffers)
    ):
        raise ValueError("Задайте разные неотрицательные пороги")
    fee = config["commission_bps"]
    return Rules(
        number(config["initial_cash"]),
        config["lot_size"],
        None if fee is None else number(fee),
        number(config["slippage_bps"]),
        config["liquidate"],
    )


def candles_from(rows):
    # Во входном JSON хранится момент закрытия, в Candle — начало.
    bars = [
        Candle(
            instant(r["at"]) - M15,
            *(number(r[k]) for k in ("open", "high", "low", "close", "volume")),
        )
        for r in rows
    ]
    checksum = hashlib.sha256()
    for bar in bars:
        prices = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        values = [bar.start.isoformat(), *(str(v.normalize()) for v in prices)]
        checksum.update((",".join(values) + "\n").encode("ascii"))
    return bars, checksum.hexdigest()


def _midnight(value):
    """Паспорт использует календарные даты МСК без времени и часового пояса."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Ожидалась дата МСК в формате ГГГГ-ММ-ДД")
    return datetime.fromisoformat(value).replace(tzinfo=MOSCOW)


def _period(meta):
    dates = meta.get("dates_msk_end_exclusive")
    if not isinstance(dates, list) or len(dates) != 4:
        raise ValueError("В паспорте прогноза нужны четыре даты МСК")
    train, valid, start, stop = map(_midnight, dates)
    if not train < valid < start < stop:
        raise ValueError("Даты обучения, валидации и проверки должны строго возрастать")
    # Только прежние файлы без версии могут не содержать контрольной суммы.
    if "forecast_version" in meta:
        if type(meta["forecast_version"]) is not int or meta["forecast_version"] not in (2, 3, 4):
            raise ValueError("Неизвестная версия прогноза")
        if not valid < _midnight(meta.get("validation_end_msk_exclusive")) <= start:
            raise ValueError("Конец валидации должен быть после её начала и не позже проверки")
        for field in ("id", "forecast_id"):
            if not isinstance(meta.get(field), str) or not re.fullmatch("[a-f0-9]{32}", meta[field]):
                raise ValueError(f"Не указан корректный идентификатор {field}")
        if not isinstance(meta.get("training_symbol"), str) or not meta["training_symbol"].strip():
            raise ValueError("Отсутствует инструмент обучения")
        if "forecasts_sha256" not in meta:
            raise ValueError("Не указана контрольная сумма прогнозов")
    elif any(key in meta for key in ("forecast_id", "validation_end_msk_exclusive", "training_symbol")):
        raise ValueError("Не указана версия прогноза")
    return start, stop


def compare(data, config, digest):
    rules = read_rules(config)
    meta = data["settings"]
    if meta.get("forecast_version") in (3, 4) or "model_version" in meta:
        from datasets.targets import target_spec

        if meta.get("forecast_version") not in (3, 4) or meta.get("model_version") != 1 or meta.get("targets") != {
            name: target_spec(name, number(meta["roundtrip_bps"])) for name in ("p_buy", "next_bps")
        }:
            raise ValueError("Несовместимый смысл целей модели.")
        if meta["forecast_version"] == 4 or "settings_sha256" in meta:
            settings = {k: v for k, v in meta.items() if k != "settings_sha256"}
            encoded = json.dumps(settings, sort_keys=True, allow_nan=False).encode()
            if meta.get("settings_sha256") != hashlib.sha256(encoded).hexdigest():
                raise ValueError("Изменились настройки прогноза.")
        else:
            warnings.warn("Пробный формат v3 не содержит контрольной суммы настроек.", stacklevel=2)
    if (
        data["symbol"] != meta["symbol"]
        or data["timeframe"] != "M15"
        or meta["timeframe"] != "M15"
        or meta["tasks"]["next_bps"]["horizon"] != 1
        or meta["tasks"]["p_buy"]["horizon"] != 4
    ):
        raise ValueError("Несовместимый инструмент, таймфрейм или горизонт")
    bars, checksum = candles_from(data["candles"])
    if any(bar.start.minute % 15 for bar in bars):
        raise ValueError("Свечи вне сетки M15")
    if checksum != meta["test_sha256"]:
        raise ValueError("Изменились свечи исходного прогноза")
    if len(data["forecasts"]) != meta["metrics"]["decisions"]:
        raise ValueError("Неполный набор прогнозов")
    # Разрешаем только моменты с полным непрерывным окном внутри местного дня.
    if meta["lookback"] != M15_LOOKBACK or meta["entry_msk"] != ["10:00", "17:00"]:
        raise ValueError("Этот протокол поддерживает восемь M15 и входы 10–17 МСК")
    start, stop = _period(meta)
    if instant(config["period_end"]) != stop:
        raise ValueError("Период начисления платы не совпадает с периодом прогнозов")
    if not bars or not start <= bars[0].start <= bars[-1].start < stop:
        raise ValueError("Свечи вне заявленного периода проверки")
    require_months(bars, start, stop)
    expected = [
        bar.start + M15
        for i, bar in enumerate(bars)
        if window_status(bars, i) == "ready"
    ]
    if [instant(r["at"]) for r in data["forecasts"]] != expected:
        raise ValueError("Нарушена временная сетка прогнозов")
    stream = json.dumps(
        data["forecasts"], sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if "forecasts_sha256" not in meta:
        warnings.warn(
            "Старый формат без контрольной суммы прогнозов. "
            "Проверка неизменности прогнозов недоступна.",
            UserWarning,
            stacklevel=2,
        )
    elif hashlib.sha256(stream.encode()).hexdigest() != meta["forecasts_sha256"]:
        raise ValueError("Изменились значения прогнозов")
    forecasts = {}
    for item in data["forecasts"]:
        if set(item) != {"at", "p_buy", "next_bps"}:
            raise ValueError("Стратегии передаются только прогнозы без будущих фактов")
        at = instant(item["at"])
        if at in forecasts:
            raise ValueError("Дубль прогноза")
        forecasts[at] = Forecast(
            float(number(item["p_buy"])), float(number(item["next_bps"]))
        )
    threshold = float(number(meta["entry_threshold"]))
    runs = []
    for buffer in [*config["buffers_bps"], None]:
        if buffer is None:
            policy, name = buy_and_hold, "Buy & Hold"
        else:
            policy = NextClose(threshold, buffer, float(rules.sell_factor))
            name = f"SELL · {buffer} б.п."
        result = simulate(
            bars,
            forecasts,
            policy,
            rules,
            last_close=instant(config["last_close"]),
            period_end=instant(config["period_end"]),
        )
        runs.append(dict(name=name, settings={"buffer_bps": buffer}, **result))

    report = {
        "id": uuid4().hex,
        "title": f"{meta['model']} · сравнение выходов",
        "symbol": data["symbol"],
        "timeframe": "M15",
        "created_at": datetime.now(MOSCOW).isoformat(),
        "source": data["source"],
        "candles": data["candles"],
        "forecasts": data["forecasts"],
        "settings": {
            "forecast_sha256": digest,
            "model": meta,
            "execution": config,
            "entry_threshold": threshold,
            "buy_target_bps": meta["roundtrip_bps"],
            "price_basis": "signal_close",
            "rounding": "ROUND_HALF_UP 0.01",
        },
        "runs": runs,
    }
    # Денежные расчёты уже завершены. Числа для браузера конвертируем только здесь.
    return json.loads(json.dumps(report, default=float, allow_nan=False))


def run(forecast: Path, root: Path, config_path=DEFAULT_CONFIG, *, lot_size=None):
    raw = forecast.read_bytes()
    config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig"))
    data = json.loads(raw)
    meta = data["settings"]
    standard = config_path.resolve() == DEFAULT_CONFIG.resolve()
    if lot_size is not None:
        if type(lot_size) is not int or lot_size < 1:
            raise ValueError("Размер лота должен быть положительным целым числом.")
        config["lot_size"] = lot_size
    elif standard and data["symbol"] != "SBER@MISX":
        raise ValueError("Для другой акции задайте --lot-size или собственный --config.")
    if standard and "forecast_version" in meta:
        # Для штатного сценария ждём закрытия в полночь, даже если CSV оборван.
        # Отдельный YAML может задавать другое плановое последнее закрытие.
        _, stop = _period(meta)
        config["period_end"] = config["last_close"] = stop.isoformat()
    result = compare(data, config, hashlib.sha256(raw).hexdigest())
    folder = save_comparison(root, result)
    print(f"Прогноз {forecast.name}, модель {result['settings']['model']['model']}")
    for trial in result["runs"]:
        m = trial["metrics"]
        print(
            f"{trial['name']}  {m['ending_equity']:.2f} ₽  {m['return_percent']:+.2f}%  "
            f"просадка {m['max_drawdown_percent']:.2f}%  сделок {m['closed_trades']}"
        )
    print(folder)
    return folder
