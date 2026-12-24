import subprocess
import sys
import warnings
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from getpass import GetPassWarning, getpass
from importlib.util import find_spec
from os import getenv
from pathlib import Path

from dotenv import dotenv_values
from finam_trade_api import FinamClient, RetryPolicy
from finam_trade_api.market_data import BarsRequest, TimeFrame
from google.protobuf.timestamp_pb2 import Timestamp
from google.type.interval_pb2 import Interval
from keyring import get_password

from tradebot.candles import Candle, validate_order

REQUEST_WINDOW = timedelta(days=30)
FINAM_SOURCE = "finam"
TIMEFRAME_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
FINAM_TIMEFRAMES = {
    5: TimeFrame.TIME_FRAME_M5,
    15: TimeFrame.TIME_FRAME_M15,
    30: TimeFrame.TIME_FRAME_M30,
    60: TimeFrame.TIME_FRAME_H1,
    240: TimeFrame.TIME_FRAME_H4,
    1440: TimeFrame.TIME_FRAME_D,
}


def secret_from_settings() -> str:
    project_env = Path(__file__).resolve().parents[2] / ".env"
    secret = getenv("TRADEBOT_FINAM_SECRET") or dotenv_values(project_env).get(
        "TRADEBOT_FINAM_SECRET"
    )
    secret = (secret or "").strip()
    if secret:
        return secret
    parts = []
    while part := get_password("FinamPy", f"access_token{len(parts)}"):
        parts.append(part)
    if not parts:
        raise ValueError(
            "Сохрани токен командой python -m tradebot.Bars --save-token или задай TRADEBOT_FINAM_SECRET."
        )
    return "".join(parts)


def open_client(secret: str | None = None) -> FinamClient:
    return FinamClient(
        secret=secret if secret is not None else secret_from_settings(),
        retry_policy=RetryPolicy(max_attempts=3),
    )


def ask_for_token() -> str:
    if find_spec("FinamPy") is None:
        raise ValueError(
            "Для сохранения токена в keyring установи FinamPy или задай TRADEBOT_FINAM_SECRET."
        )
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            secret = getpass("Токен Finam для чтения: ").strip()
        except (GetPassWarning, EOFError):
            raise ValueError(
                "Запусти сохранение токена в интерактивном терминале."
            ) from None
    if not secret:
        raise ValueError("Токен не введён.")
    return secret


def save_token(secret: str) -> None:
    # The two SDKs register conflicting protobuf descriptors in one process.
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "tradebot._finam_token_storage"],
        input=secret,
        encoding="utf-8",
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode:
        raise ValueError("FinamPy не смог сохранить токен в системном хранилище.")


def request_windows(start: datetime, end: datetime):
    while start < end:
        stop = min(start + REQUEST_WINDOW, end)
        yield start, stop
        start = stop


def read_bars(
    client: FinamClient, symbol: str, start: datetime, end: datetime, timeframe: int
) -> list[Candle]:
    first = Timestamp()
    first.FromDatetime(start)
    last = Timestamp()
    last.FromDatetime(end)
    request = BarsRequest(
        symbol=symbol,
        timeframe=FINAM_TIMEFRAMES[timeframe],
        interval=Interval(start_time=first, end_time=last),
    )
    response = client.market_data.Bars(request, timeout=30)
    candles = []
    floor = first.ToNanoseconds()
    ceiling = last.ToNanoseconds()
    day_ns = 86_400 * 10**9
    for bar in response.bars:
        nanoseconds = bar.timestamp.ToNanoseconds()
        if nanoseconds == ceiling:
            continue
        # Для D1 Finam может вернуть свечу предшествующей даты на границе запроса.
        if timeframe == 1440 and floor - day_ns <= nanoseconds < floor:
            continue
        if not floor <= nanoseconds < ceiling or nanoseconds % 10**9:
            raise ValueError(
                "Finam вернул свечу за пределами окна или с дробной секундой."
            )
        try:
            candles.append(
                Candle(
                    start=bar.timestamp.ToDatetime(tzinfo=UTC),
                    open=Decimal(bar.open.value),
                    high=Decimal(bar.high.value),
                    low=Decimal(bar.low.value),
                    close=Decimal(bar.close.value),
                    volume=Decimal(bar.volume.value),
                )
            )
        except InvalidOperation:
            raise ValueError("Finam вернул нечисловые OHLCV.") from None
    validate_order(candles)
    return candles
