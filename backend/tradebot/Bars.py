"""Проверить свечи Finam или загрузить историю в PostgreSQL."""

import argparse
import sys
from datetime import UTC, date, datetime, time, timedelta

from grpc import RpcError
from sqlalchemy.exc import SQLAlchemyError

from Database.candle_store import CandleStore
from Database.create_db import make_engine, migrate
from tradebot.candles import MOSCOW
from tradebot.finam import (
    FINAM_SOURCE,
    TIMEFRAME_MINUTES,
    ask_for_token,
    open_client,
    read_bars,
    request_windows,
    save_token,
)
from tradebot.reconciliation import compare_window, values


def closed_bar_boundary(now: datetime, timeframe: int = 5) -> datetime:
    if timeframe >= 240:
        # H4 и D1 привязаны к сессии. Берём только завершённые даты по Москве.
        today = now.astimezone(MOSCOW).date()
        return datetime.combine(today, time.min, MOSCOW).astimezone(UTC)
    utc = now.astimezone(UTC)
    return utc.replace(minute=0, second=0, microsecond=0) + timedelta(
        minutes=utc.minute // timeframe * timeframe
    )


def import_candles(store: CandleStore, start: datetime, end: datetime) -> int:
    """Ручной запуск сверяет весь диапазон. Ранее сохранённые значения защищены."""
    total = 0
    unresolved = 0
    with open_client() as client:
        for lower, upper in request_windows(start, end):
            candles = None
            try:
                candles = read_bars(client, store.symbol, lower, upper, store.timeframe)
                local = store.read(lower, upper)
                diff = compare_window(local, candles, lower, upper, store.timeframe)
                print(f"{store.symbol} {store.timeframe} мин · UTC [{lower}, {upper})")
                print(
                    f"Добавить {len(diff.new)}, расхождений {len(diff.changed)}, "
                    f"только в БД {len(diff.only_local)}."
                )
                if diff.only_local:
                    print(
                        "В ответе нет локальных свечей. Удаления не будет. Первая метка:",
                        diff.only_local[0].isoformat(),
                    )
                approved = False
                if diff.changed:
                    for old, new in diff.changed:
                        print(
                            old.start.isoformat(),
                            "БД",
                            values(old),
                            "Finam",
                            values(new),
                        )
                    try:
                        answer = input(
                            f"Заменить {len(diff.changed)} изменённых свечей этого окна? "
                            "Для подтверждения напишите ИСПРАВИТЬ, иначе Enter: "
                        )
                        approved = answer.strip() == "ИСПРАВИТЬ"
                    except (EOFError, OSError):
                        print("Подтверждения нет, оставляем старые значения.")
                inserted = store.synchronize(
                    lower, upper, local, candles, approved=approved
                )
                if diff.only_local or (diff.changed and not approved):
                    unresolved += 1
            except (RpcError, SQLAlchemyError, ValueError) as error:
                kind = (
                    error.code().name
                    if isinstance(error, RpcError)
                    else type(error).__name__
                )
                try:
                    store.failure(
                        lower, upper, kind, None if candles is None else len(candles)
                    )
                except SQLAlchemyError:
                    print(
                        "Не удалось записать ошибку окна в PostgreSQL.", file=sys.stderr
                    )
                raise
            total += inserted
            local_lower = lower.astimezone(MOSCOW).isoformat(timespec="minutes")
            local_upper = upper.astimezone(MOSCOW).isoformat(timespec="minutes")
            print(
                f"{local_lower} — {local_upper} | Finam {len(candles):,} | новых в БД {inserted:,}"
            )
    if unresolved:
        raise ValueError(
            f"Окон для проверки: {unresolved}. Новых свечей сохранено: {total}. "
            "Расхождения записаны в ingestion_runs со статусом review."
        )
    return total


def check_candles(symbol: str, frame: str, end: datetime, *, save: bool) -> int:
    start = end - timedelta(days=3)
    secret = ask_for_token() if save else None
    with open_client(secret) as client:
        candles = read_bars(client, symbol, start, end, TIMEFRAME_MINUTES[frame])
    if secret is not None:
        save_token(secret)
    print(f"{symbol} {frame} | UTC [{start.isoformat()}, {end.isoformat()})")
    print(f"Получено закрытых свечей: {len(candles)}")
    if not candles:
        return 1
    latest = candles[-1]
    print(f"Последняя свеча (UTC): {latest.start.isoformat()}")
    print(
        f"O={latest.open} H={latest.high} L={latest.low} C={latest.close} V={latest.volume}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbol",
        nargs="+",
        default=["SBER@MISX"],
        help="Инструмент Finam в формате ТИКЕР@ПЛОЩАДКА",
    )
    parser.add_argument(
        "--timeframe",
        nargs="+",
        choices=tuple(TIMEFRAME_MINUTES),
        default=["M5"],
        help="Один или несколько таймфреймов. По умолчанию M5.",
    )
    parser.add_argument(
        "--start", type=date.fromisoformat, help="Первая дата для загрузки в базу, МСК"
    )
    parser.add_argument(
        "--end", type=date.fromisoformat, help="Дата окончания, исключая её, МСК"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Проверить свечи Finam без записи в PostgreSQL",
    )
    mode.add_argument(
        "--save-token",
        action="store_true",
        help="Сохранить токен в системном хранилище и проверить свечи",
    )
    args = parser.parse_args()
    symbols = list(dict.fromkeys(value.strip() for value in args.symbol))
    for symbol in symbols:
        parts = symbol.split("@")
        if len(parts) != 2 or not all(
            part and not any(char.isspace() for char in part) for part in parts
        ):
            parser.error("--symbol должен иметь формат ТИКЕР@ПЛОЩАДКА.")
    now = datetime.now(UTC)
    frames = dict.fromkeys(args.timeframe)
    if args.check or args.save_token:
        if len(symbols) != 1:
            parser.error("Для проверки укажите один инструмент.")
        if args.start or args.end:
            parser.error("--start и --end задаются для загрузки в PostgreSQL.")
        if len(frames) != 1:
            parser.error("Для проверки укажи один таймфрейм.")
        frame = args.timeframe[0]
        end = closed_bar_boundary(now, TIMEFRAME_MINUTES[frame])
        try:
            return check_candles(symbols[0], frame, end, save=args.save_token)
        except RpcError as error:
            print(f"Finam — {error.code().name}.", file=sys.stderr)
        except (OSError, ValueError) as error:
            print(error, file=sys.stderr)
        return 1
    if args.start is None:
        parser.error("Для загрузки в PostgreSQL укажи --start.")
    start = datetime.combine(args.start, time.min, MOSCOW).astimezone(UTC)
    ends = {}
    for frame in frames:
        closed_end = closed_bar_boundary(now, TIMEFRAME_MINUTES[frame])
        end = (
            datetime.combine(args.end, time.min, MOSCOW).astimezone(UTC)
            if args.end
            else closed_end
        )
        if not start < end <= closed_end:
            parser.error(f"{frame}: проверь --start и --end для закрытых свечей.")
        ends[frame] = end

    try:
        engine = make_engine()
        try:
            migrate(engine)
            for symbol in symbols:
                for frame, end in ends.items():
                    print(f"{symbol} {frame}", flush=True)
                    store = CandleStore(
                        engine, symbol, FINAM_SOURCE, TIMEFRAME_MINUTES[frame]
                    )
                    inserted = import_candles(store, start, end)
                    print(f"{symbol} {frame} | новых свечей {inserted:,}")
        finally:
            engine.dispose()
    except RpcError as error:
        print(f"Finam — {error.code().name}.", file=sys.stderr)
        return 1
    except SQLAlchemyError as error:
        print(
            f"PostgreSQL — {type(error).__name__}. Проверь параметры в backend/Database/.env.",
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
