"""Сверка с синтетическим ответом Finam. Запросов к брокеру нет."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from os import getenv
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from Database.candle_store import CandleStore
from Database.create_db import DATABASE_DIR, migrate
from tradebot import Bars
from tradebot.candles import M5, M15, Candle
from tradebot.reconciliation import compare_window

START = datetime(2026, 9, 1, 7, tzinfo=UTC)
END = START + M15 * 5
BARS = [Candle(START + i * M15, *[Decimal(100)] * 5) for i in range(5)]
CHANGE = replace(BARS[1], volume=Decimal("101.02"))


def test_diff_reports_missing_start_middle_and_end_without_mutation():
    local = [BARS[1], BARS[3]]
    diff = compare_window(local, BARS, START, END, 15)
    assert diff.new == BARS[::2]
    assert not diff.changed and not diff.only_local
    assert local == [BARS[1], BARS[3]]
    assert compare_window(BARS, [], START, END, 15).only_local == [
        b.start for b in BARS
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [BARS[0], BARS[0]],
        BARS[::-1],
        [replace(BARS[0], start=START + M5)],
        [replace(BARS[0], start=END)],
    ],
)
def test_bad_windows(rows):
    with pytest.raises(ValueError):
        compare_window([], rows, START, END, 15)


@pytest.mark.parametrize("answer", ["", "yes", "ИСПРАВИТЬ", None])
def test_manual_sync_requires_exact_approval(monkeypatch, answer):
    approvals = []

    class Store:
        timeframe = 15
        symbol = "SBER@MISX"

        def read(self, *args):
            return BARS

        def synchronize(self, lower, upper, local, remote, *, approved):
            approvals.append(approved)
            return 0

    def prompt(_):
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(Bars, "open_client", nullcontext)
    monkeypatch.setattr(Bars, "read_bars", lambda *_: [BARS[0], CHANGE, *BARS[2:]])
    if answer == "ИСПРАВИТЬ":
        assert Bars.import_candles(Store(), START, END) == 0
    else:
        with pytest.raises(ValueError, match="review"):
            Bars.import_candles(Store(), START, END)
    assert approvals == [answer == "ИСПРАВИТЬ"]


def test_postgres_sync_is_audited_and_rejects_stale_approval():
    url = getenv("TRADEBOT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("TRADEBOT_TEST_DATABASE_URL is not configured")
    url = make_url(url).set(drivername="postgresql+psycopg")
    base = create_engine(url)
    schema = f"sync_test_{uuid4().hex}"
    with base.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        # Обновляем предыдущую схему с заполненной историей и повторяем миграцию.
        config = Config()
        config.set_main_option(
            "script_location", str(DATABASE_DIR / "migrations").replace("%", "%%")
        )
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "0001_market_data")
        previous = CandleStore(engine, "SBER@MISX", "finam", 15)
        local = [BARS[1], BARS[3]]
        assert previous.save(START, END, local) == 2
        migrate(engine)
        migrate(engine)
        store = CandleStore(engine, "SBER@MISX", "finam", 15)
        assert store.read_cached(START, END) == local
        revised = [BARS[0], CHANGE, *BARS[2:]]
        assert store.synchronize(START, END, local, revised) == 3
        assert store.read(START, END) == BARS
        assert store.synchronize(START, END, BARS, []) == 0
        assert store.read(START, END) == BARS
        assert store.synchronize(START, END, BARS, revised, approved=True) == 0
        with pytest.raises(ValueError, match="изменилась"):
            store.synchronize(START, END, BARS, BARS, approved=True)
        assert store.read_cached(START, END) == revised
        cut = revised[2].start
        assert store.preceding(cut, 2) + store.read_cached(cut, END) == revised
        assert store.preceding(cut, 1) == revised[1:2]
        assert store.synchronize(START, END, revised, revised) == 0
        with engine.connect() as conn:
            c = store.runs.c
            rows = conn.execute(select(c.status, c.changes).order_by(c.id)).all()
        assert [r.status for r in rows] == ["ok", "review", "review", "ok", "ok"]
        assert rows[0].changes is None
        assert rows[1].changes["corrections"][0]["applied"] is False
        assert len(rows[2].changes["only_local"]) == 5
        change = rows[3].changes["corrections"][0]
        assert change["applied"] and change["old"]["volume"] == "100"
        assert change["new"]["volume"] == "101.02"
    finally:
        engine.dispose()
        with base.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        base.dispose()


def test_malformed_provider_data_logged_without_confirmation(monkeypatch):
    failures = []

    class Store:
        timeframe = 15
        symbol = "SBER@MISX"

        def read(self, *args):
            return BARS

        def failure(self, *args):
            failures.append(args)

    monkeypatch.setattr(Bars, "open_client", nullcontext)
    monkeypatch.setattr(Bars, "read_bars", lambda *_: [BARS[2], BARS[1]])
    with pytest.raises(ValueError, match="порядок"):
        Bars.import_candles(Store(), START, END)
    assert failures == [(START, END, "ValueError", 2)]


def test_multi_symbol_import(monkeypatch):
    import sys
    from types import SimpleNamespace

    requests = []
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "Bars",
            "--symbol",
            "SBER@MISX",
            "GAZP@MISX",
            "GAZP@MISX",
            "--timeframe",
            "M15",
            "H1",
            "--start",
            "2024-01-01",
            "--end",
            "2024-01-02",
        ],
    )
    monkeypatch.setattr(
        Bars, "make_engine", lambda: SimpleNamespace(dispose=lambda: None)
    )
    monkeypatch.setattr(Bars, "migrate", lambda engine: None)
    monkeypatch.setattr(
        Bars, "CandleStore", lambda engine, symbol, source, frame: (symbol, frame)
    )

    def record(store, start, end):
        requests.append(store)
        return 0

    monkeypatch.setattr(Bars, "import_candles", record)
    assert Bars.main() == 0
    assert requests == [
        (name, frame) for name in ("SBER@MISX", "GAZP@MISX") for frame in (15, 60)
    ]
