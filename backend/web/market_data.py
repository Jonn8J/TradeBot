"""Просмотр отчётов B00 и явное чтение котировок. Без импорта и запуска БД."""

import json
import os
from collections import Counter
from datetime import UTC, timedelta
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from Database.candle_store import list_candle_series
from datasets.sber_m15 import bounds, checked_symbol
from tradebot.candles import MOSCOW, Candle, validate_order

MAX_BARS = 100_000
REPORT_LIMIT = 8 * 1024 * 1024


def _fold(fold):
    dates = fold["dates"]
    if len(dates) != 4:
        raise ValueError
    bounds(*dates)
    sets = {}
    for key in ("train", "validation", "test"):
        sample = fold["sets"][key]
        counts = {}
        for field in (
            "bars",
            "ready",
            "warmup",
            "history",
            "break",
            "gap",
            "indicator_gap",
            "scored_1",
            "scored_4",
        ):
            n = (
                sample[field]
                if field in ("bars", "ready", "scored_1", "scored_4")
                else sample.get(field, 0)
            )
            if type(n) is not int or n < 0:
                raise ValueError
            counts[field] = n
        sets[key] = counts
    scaler = fold["scaler"]
    issues = fold["intervals"]
    return {
        "dates": dates,
        "sets": sets,
        "scaler": {
            k: scaler[k] for k in ("names", "offset", "scale", "rows", "scaling")
        },
        "intervals": Counter(x["kind"] for x in issues),
        "unresolved": [
            {"from": x["from"], "to": x["to"]}
            for x in issues
            if x["kind"] == "unresolved"
        ],
        "history_sha256": fold["history_sha256"],
    }


def preparations(root: Path | None) -> dict:
    """Только явное содержимое отчётов. Не связываем их с B01 по похожим датам."""
    items, invalid = [], 0
    if root is None or not root.is_dir() or root.is_symlink() or root.is_junction():
        return {"items": [], "invalid": 0}
    for folder in sorted(root.iterdir(), reverse=True):
        if folder.name.startswith(".") or folder.is_symlink() or folder.is_junction():
            continue
        path = folder / "preparation.json"
        try:
            if path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size > REPORT_LIMIT:
                raise ValueError
            report = json.loads(path.read_bytes())
            plan = report["plan"]
            folds = [_fold(fold) for fold in report["folds"]]
            if not folds or report["source"] not in ("CSV", "PostgreSQL"):
                raise ValueError
            item = {
                "id": folder.name,
                "symbol": checked_symbol(plan["study"]["symbol"]),
                "source": report["source"],
                "lookback": int(plan["lookback"]),
                "folds": folds,
            }
            json.dumps(item, allow_nan=False)
            items.append(item)
        except (
            OSError,
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            OverflowError,
            RecursionError,
        ):
            invalid += 1
    return {"items": items, "invalid": invalid}


def _bars(connection, symbol, timeframe, source, start, end):
    # CandleStore.__init__ выполняет INSERT инструмента. Здесь только SELECT.
    ticker, venue = symbol.split("@")
    query = text("""
        SELECT c.start_at, c.open, c.high, c.low, c.close, c.volume
        FROM candles AS c JOIN instruments AS i ON i.id = c.instrument_id
        WHERE i.ticker = :ticker AND i.venue = :venue
          AND c.source = :source AND c.timeframe = :timeframe
          AND c.start_at >= :start AND c.start_at < :end
        ORDER BY c.start_at LIMIT :limit
    """)
    result = connection.execute(
        query,
        dict(
            ticker=ticker,
            venue=venue,
            timeframe=timeframe,
            source=source,
            start=start,
            end=end,
            limit=MAX_BARS + 1,
        ),
    )
    bars = [Candle(at.astimezone(UTC), *values) for at, *values in result]
    if len(bars) > MAX_BARS:
        raise ValueError("Слишком много свечей. Выберите более короткий период.")
    validate_order(bars)
    return [
        {
            "at": (bar.start + timedelta(minutes=timeframe))
            .astimezone(MOSCOW)
            .isoformat(),
            **{
                name: float(getattr(bar, name))
                for name in ("open", "high", "low", "close", "volume")
            },
        }
        for bar in bars
    ]


def market(symbol=None, *, source=None, timeframe=None, start=None, end=None):
    """Время выборки по началу свечи, время для графика по закрытию."""
    if symbol is not None:
        symbol = checked_symbol(symbol)
        start, end = bounds(start, end)
        if (
            not source
            or not str(timeframe).isdecimal()
            or not 1 <= int(timeframe) <= 1440
        ):
            raise ValueError("Выберите инструмент и период свечи из каталога БД.")
        timeframe = int(timeframe)
    url = os.environ.get("TRADEBOT_DATABASE_URL")
    if not url:
        raise ValueError(
            "Подключение PostgreSQL не настроено. Укажите TRADEBOT_DATABASE_URL."
        )
    try:
        if make_url(url).get_backend_name() != "postgresql":
            raise ValueError
        engine = create_engine(
            url,
            hide_parameters=True,
            connect_args={
                "connect_timeout": 4,
                "options": "-c default_transaction_read_only=on -c statement_timeout=10000",
            },
        )
    except (SQLAlchemyError, ValueError, ImportError) as exc:
        raise ValueError("Проверьте локальную настройку PostgreSQL.") from exc
    try:
        if symbol is None:
            return {
                "items": [
                    dict(
                        symbol=s.symbol,
                        timeframe=s.timeframe,
                        source=s.source,
                        count=s.count,
                        first=s.first_at.astimezone(MOSCOW).date().isoformat(),
                        last=s.last_at.astimezone(MOSCOW).date().isoformat(),
                    )
                    for s in list_candle_series(engine)
                ]
            }
        with engine.connect() as connection:
            candles = _bars(connection, symbol, timeframe, source, start, end)
        return {
            "candles": candles,
            "symbol": symbol,
            "timeframe": f"M{timeframe}",
            "source": f"PostgreSQL · {source}",
        }
    except (SQLAlchemyError, OSError) as exc:
        raise ValueError(
            "Не удалось прочитать PostgreSQL. Проверьте подключение и схему БД."
        ) from exc
    finally:
        engine.dispose()
