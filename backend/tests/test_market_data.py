import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from Database.candle_store import CandleSeries
from web import market_data


def test_preparations_separate_walk_forward_steps_and_skip_invalid(tmp_path):
    root = tmp_path / "preparations"
    assert (
        market_data.preparations(None)
        == market_data.preparations(root)
        == {"items": [], "invalid": 0}
    )
    report = root / "example"
    report.mkdir(parents=True)
    sample = {"bars": 22, "ready": 20, "warmup": 2, "scored_1": 19, "scored_4": 16}
    fold = {
        "dates": ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01"],
        "history_sha256": "a" * 64,
        "scaler": {
            "names": ["open"],
            "offset": [3],
            "scale": [1],
            "rows": 15,
            "scaling": "standard",
        },
        "sets": dict.fromkeys(("train", "validation", "test"), sample),
        "intervals": [
            {"kind": "day_change"},
            {
                "kind": "unresolved",
                "from": "2024-03-01T10:00:00+03:00",
                "to": "2024-03-01T10:30:00+03:00",
            },
        ],
    }
    data = {
        "plan": {"study": {"symbol": "SBER@MISX"}, "lookback": 8, "unused": "redacted"},
        "source": "CSV",
        "folds": [
            fold,
            {
                **fold,
                "dates": ["2024-01-01", "2024-03-01", "2024-04-01", "2024-05-01"],
                "scaler": {**fold["scaler"], "offset": [9]},
            },
        ],
    }
    (report / "preparation.json").write_text(json.dumps(data))
    for kind, body in {
        "broken": "{",
        "nan": json.dumps({**data, "plan": None}),
    }.items():
        (root / kind).mkdir()
        (root / kind / "preparation.json").write_text(body)
    result = market_data.preparations(root)
    assert result["invalid"] == 2 and len(result["items"]) == 1
    assert "redacted" not in json.dumps(result)
    first, second = result["items"][0]["folds"]
    assert first["scaler"]["offset"] == [3] and second["scaler"]["offset"] == [9]
    assert first["sets"]["test"]["scored_4"] == 16
    assert first["sets"]["test"]["scored_1"] == 19
    assert first["intervals"]["day_change"] == 1
    assert len(first["unresolved"]) == 1


@pytest.fixture
def db(monkeypatch):
    create = MagicMock()
    monkeypatch.setattr(market_data, "create_engine", create)
    monkeypatch.setenv(
        "TRADEBOT_DATABASE_URL", "postgresql+psycopg://user:secret@localhost/example"
    )
    return create


def test_market_catalog_readonly_no_credentials(db, monkeypatch):
    first = datetime(2026, 8, 31, 21, tzinfo=UTC)
    series = CandleSeries("SBER@MISX", "finam", 15, first, first, 1)
    monkeypatch.setattr(market_data, "list_candle_series", lambda engine: [series])
    assert market_data.market() == {
        "items": [
            {
                "symbol": "SBER@MISX",
                "timeframe": 15,
                "source": "finam",
                "count": 1,
                "first": "2026-09-01",
                "last": "2026-09-01",
            }
        ]
    }
    assert (
        "default_transaction_read_only=on"
        in db.call_args.kwargs["connect_args"]["options"]
    )
    db.return_value.dispose.assert_called_once()


def test_market_by_start_in_moscow_display_by_close(db):
    connection = db.return_value.connect.return_value.__enter__.return_value
    connection.execute.return_value = [
        (
            datetime(2026, 9, 1, 20, 45, tzinfo=UTC),
            *map(Decimal, (100, 105, 95, 102, 120)),
        )
    ]
    result = market_data.market(
        "SBER", source="finam", timeframe="15", start="2026-09-01", end="2026-09-02"
    )
    query, params = connection.execute.call_args.args
    assert str(query).strip().startswith("SELECT")
    assert params["start"] == datetime(2026, 8, 31, 21, tzinfo=UTC)
    assert params["end"] == datetime(2026, 9, 1, 21, tzinfo=UTC)
    assert result["candles"][0]["at"] == "2026-09-02T00:00:00+03:00"
    assert result["candles"][0]["close"] == 102
    assert result["symbol"] == "SBER@MISX"
    db.return_value.dispose.assert_called_once()


def test_market_reject_invalid_range_before_connecting(db):
    with pytest.raises(ValueError):
        market_data.market(
            "SBER", timeframe="15", source="finam", start="2026-10-01", end="2026-09-01"
        )
    db.assert_not_called()


def test_market_errors_hide_database_details(db, monkeypatch):
    db.side_effect = OperationalError("user:secret", {}, OSError())
    with pytest.raises(ValueError) as err:
        market_data.market()
    assert "secret" not in str(err.value)
    monkeypatch.delenv("TRADEBOT_DATABASE_URL")
    with pytest.raises(ValueError, match="TRADEBOT_DATABASE_URL"):
        market_data.market()
