"""Чтение и запись свечей и журналирование их импорта в PostgreSQL."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import MetaData, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from tradebot.candles import Candle
from tradebot.reconciliation import compare_window


@dataclass(frozen=True)
class CandleSeries:
    symbol: str
    source: str
    timeframe: int
    first_at: datetime
    last_at: datetime
    count: int


def list_candle_series(engine: Engine) -> list[CandleSeries]:
    schema = MetaData()
    schema.reflect(engine, only=("instruments", "candles"))
    instruments = schema.tables["instruments"]
    candles = schema.tables["candles"]
    ticker, venue = instruments.c.ticker, instruments.c.venue
    source, timeframe = candles.c.source, candles.c.timeframe
    query = (
        select(
            ticker,
            venue,
            source,
            timeframe,
            func.min(candles.c.start_at),
            func.max(candles.c.start_at),
            func.count(),
        )
        .join_from(candles, instruments)
        .group_by(ticker, venue, source, timeframe)
        .order_by(ticker, venue, source, timeframe)
    )
    with engine.connect() as connection:
        return [
            CandleSeries(f"{ticker}@{venue}", source, timeframe, first, last, count)
            for ticker, venue, source, timeframe, first, last, count in connection.execute(
                query
            )
        ]


class CandleStore:
    def __init__(self, engine: Engine, symbol: str, source: str, timeframe: int = 5):
        self.engine = engine
        self.symbol = symbol
        self.source = source
        self.timeframe = timeframe  # Длительность свечи в минутах.
        schema = MetaData()
        schema.reflect(engine, only=("instruments", "candles", "ingestion_runs"))
        instruments = schema.tables["instruments"]
        self.candles = schema.tables["candles"]
        self.runs = schema.tables["ingestion_runs"]
        ticker, venue = symbol.split("@", maxsplit=1)
        with engine.begin() as connection:
            connection.execute(
                insert(instruments)
                .values(ticker=ticker, venue=venue)
                .on_conflict_do_nothing()
            )
            self.instrument_id = connection.execute(
                select(instruments.c.id).where(
                    instruments.c.ticker == ticker, instruments.c.venue == venue
                )
            ).scalar_one()

    def _read(
        self, connection: Connection, start: datetime, end: datetime
    ) -> list[Candle]:
        columns = self.candles.c
        rows = connection.execute(
            select(
                columns.start_at,
                columns.open,
                columns.high,
                columns.low,
                columns.close,
                columns.volume,
            )
            .where(
                columns.instrument_id == self.instrument_id,
                columns.source == self.source,
                columns.timeframe == self.timeframe,
                columns.start_at >= start,
                columns.start_at < end,
            )
            .order_by(columns.start_at)
        )
        return [Candle(row[0].astimezone(UTC), *row[1:]) for row in rows]

    def read(self, start: datetime, end: datetime) -> list[Candle]:
        with self.engine.connect() as connection:
            return self._read(connection, start, end)

    def preceding(self, start: datetime, count: int) -> list[Candle]:
        """Наблюдения для прогрева до начала периода, включая прошлые сессии."""
        if count <= 0:
            return []
        c = self.candles.c
        query = (
            select(c.start_at, c.open, c.high, c.low, c.close, c.volume)
            .where(
                c.instrument_id == self.instrument_id,
                c.source == self.source,
                c.timeframe == self.timeframe,
                c.start_at < start,
            )
            .order_by(c.start_at.desc())
            .limit(count)
        )
        with self.engine.connect() as connection:
            rows = connection.execute(query).all()
        return [Candle(row[0].astimezone(UTC), *row[1:]) for row in reversed(rows)]

    def read_cached(self, start: datetime, end: datetime) -> list[Candle]:
        columns = self.runs.c
        with self.engine.connect() as connection:
            windows = connection.execute(
                select(columns.start_at, columns.end_at)
                .where(
                    columns.instrument_id == self.instrument_id,
                    columns.source == self.source,
                    columns.timeframe == self.timeframe,
                    columns.status == "ok",
                    columns.start_at < end,
                    columns.end_at > start,
                )
                .order_by(columns.start_at)
            )
            # Успешные окна могут перекрываться. Проверяем, что между ними нет разрыва.
            cursor = start
            for lower, upper in windows:
                if lower > cursor:
                    break
                cursor = max(cursor, upper)
            if cursor < end:
                raise ValueError(
                    "В PostgreSQL нет подтверждённой загрузки за весь период. Запусти первый импорт."
                )
            return self._read(connection, start, end)

    def _log(
        self, connection: Connection, start: datetime, end: datetime, **result
    ) -> None:
        connection.execute(
            self.runs.insert().values(
                instrument_id=self.instrument_id,
                source=self.source,
                source_symbol=self.symbol,
                timeframe=self.timeframe,
                start_at=start,
                end_at=end,
                **result,
            )
        )

    def _insert(self, connection, candles):
        inserted = 0
        for offset in range(0, len(candles), 500):
            rows = []
            for candle in candles[offset : offset + 500]:
                values = asdict(candle)
                values.update(
                    start_at=values.pop("start"),
                    instrument_id=self.instrument_id,
                    source=self.source,
                    timeframe=self.timeframe,
                )
                rows.append(values)
            statement = insert(self.candles).values(rows).on_conflict_do_nothing()
            inserted += len(
                connection.execute(statement.returning(self.candles.c.start_at)).all()
            )
        return inserted

    def synchronize(self, start, end, local, remote, *, approved=False) -> int:
        """Подтверждение относится к конкретному снимку. Не держим транзакцию во время ввода."""
        diff = compare_window(local, remote, start, end, self.timeframe)
        if type(approved) is not bool:
            raise ValueError("Требуется явное подтверждение.")
        with self.engine.begin() as connection:
            # При конкурирующих запусках первый успешный импорт меняет снимок.
            instruments = self.candles.metadata.tables["instruments"]
            connection.execute(
                select(instruments.c.id)
                .where(instruments.c.id == self.instrument_id)
                .with_for_update()
            ).scalar_one()
            if self._read(connection, start, end) != local:
                raise ValueError(
                    "История изменилась во время сверки. Повторите запрос."
                )
            inserted = self._insert(connection, diff.new)
            expected = {bar.start: bar for bar in [*local, *diff.new]}
            if approved:
                c = self.candles.c
                for old, new in diff.changed:
                    fields = asdict(new)
                    fields.pop("start")
                    connection.execute(
                        self.candles.update()
                        .where(
                            c.instrument_id == self.instrument_id,
                            c.source == self.source,
                            c.timeframe == self.timeframe,
                            c.start_at == old.start,
                        )
                        .values(**fields, received_at=func.now())
                    )
                    expected[new.start] = new
            target = [expected[t] for t in sorted(expected)]
            if self._read(connection, start, end) != target:
                raise ValueError("Контроль после сверки не пройден. Окно отменено.")
            unresolved = diff.only_local or (diff.changed and not approved)
            self._log(
                connection,
                start,
                end,
                status="review" if unresolved else "ok",
                changes=diff.history(approved),
                read_count=len(remote),
                inserted_count=inserted,
            )
        return inserted

    def save(self, start: datetime, end: datetime, candles: list[Candle]) -> int:
        with self.engine.begin() as connection:
            inserted = self._insert(connection, candles)
            # Повторная загрузка допустима, пока значения и покрытие совпадают.
            # Расхождение откатывает вставку всего окна вместо обновления старых свечей.
            if self._read(connection, start, end) != candles:
                raise ValueError(
                    "Значения или покрытие окна разошлись с PostgreSQL. Пакет отменён."
                )
            self._log(
                connection,
                start,
                end,
                status="ok",
                read_count=len(candles),
                inserted_count=inserted,
            )
        return inserted

    def failure(
        self, start: datetime, end: datetime, error: str, read_count: int | None
    ) -> None:
        with self.engine.begin() as connection:
            self._log(
                connection,
                start,
                end,
                status="error",
                error=error,
                read_count=read_count,
                inserted_count=0,
            )
