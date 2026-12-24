"""Небольшой архив B01–B03 без обучения, сервера и доступа к данным пользователя."""

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from uuid import uuid4

import pytest
from filelock import FileLock, Timeout

from results.packages import save_comparison
from web.research_catalog import ResearchCatalog


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive(tmp_path, *, legacy=False):
    model = tmp_path / "training" / "example"
    train_id, forecast_id, simulation_id = (uuid4().hex for _ in range(3))
    at = "2026-09-01T10:00:00+03:00"
    settings = dict(
        id=train_id,
        symbol="SBER",
        timeframe="M15",
        model="LightGBM",
        dates_msk_end_exclusive=[
            "2023-08-01",
            "2026-08-01",
            "2026-09-01",
            "2026-12-01",
        ],
        features=["close"],
        lookback=8,
        preprocessing="identity / float32",
        parameters={"seed": 42, "cache_path": "private-folder"},
    )
    write(model / "model.json", settings)
    forecasts = [dict(at=at, p_buy=0.42, next_bps=-1)]
    settings["metrics"] = {"decisions": 1, "bars": 1}
    settings["test_sha256"] = hashlib.sha256(
        b"2026-09-01T06:45:00+00:00,1,1,1,1,5\n"
    ).hexdigest()
    if not legacy:
        settings.update(
            forecast_version=2,
            forecast_id=forecast_id,
            forecasts_sha256=hashlib.sha256(
                json.dumps(forecasts, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        )
    forecast = dict(
        symbol="SBER",
        timeframe="M15",
        source="Finam CSV",
        settings=settings,
        candles=[dict(at=at, open=1, high=1, low=1, close=1, volume=5)],
        forecasts=forecasts,
    )
    out = model if legacy else model / "forecasts" / "one"
    digest = write(out / "forecast.json", forecast)
    comparison = dict(
        forecast,
        id=simulation_id,
        created_at=at,
        title="Проверка",
        settings={"model": settings, "forecast_sha256": digest},
        runs=[
            dict(
                name=s,
                metrics={"closed_trades": 0},
                decisions=[dict(at=at, signal="HOLD", action="HOLD", equity=5)],
            )
            for s in ("SELL 0", "SELL 5", "Buy & Hold")
        ],
    )
    folder = save_comparison(tmp_path / "comparisons", comparison)
    return (
        model,
        out,
        folder,
        [
            "train:" + train_id,
            "forecast:" + (digest if legacy else forecast_id),
            "simulation:" + simulation_id,
        ],
    )


def catalog(tmp_path):
    return ResearchCatalog(tmp_path / "comparisons", training=tmp_path / "training")


@pytest.mark.parametrize("legacy", [False, True])
def test_one_record_per_operation_and_identity_not_folder(tmp_path, legacy):
    model, _, folder, keys = archive(tmp_path, legacy=legacy)
    train, forecast, simulation = keys
    c = catalog(tmp_path)
    listing = c.listing()
    assert not listing["warnings"]
    items = {item["key"]: item for item in listing["items"]}
    assert set(items) == set(keys)
    assert items[forecast]["parent"] == train
    assert items[simulation]["parent"] == forecast
    assert items[train]["created_at"] is None
    assert items[forecast]["created_at"] is None
    assert len(items[simulation]["variants"]) == 3
    assert bool(items[forecast]["warnings"]) == legacy
    assert c.data(train)["candles"] == []
    assert c.data(simulation)["forecasts"] == c.data(forecast)["forecasts"]
    assert c.data(forecast)["lookback"] == 8
    for key in keys:
        detail = c.detail(key)
        assert detail["item"] == items[key]
        text = json.dumps(detail)
        assert "private-folder" not in text and str(tmp_path.name) not in text
    folder.rename(folder.with_name("imported"))
    model.rename(model.with_name("new name"))
    assert {row["key"] for row in c.listing()["items"]} == set(keys)


def test_explicit_comparisons_only_never_read_training_and_reject_paths(tmp_path):
    _, _, _, (_, _, key) = archive(tmp_path)
    c = ResearchCatalog(tmp_path / "comparisons")
    assert [i["key"] for i in c.listing()["items"]] == [key]
    assert c.detail(key)["item"]["parent"] is None
    with pytest.raises(KeyError):
        c.detail("../training/example")


def test_duplicate_ids_are_not_selected_and_cached_files_are_rechecked(tmp_path):
    _, _, folder, (_, _, key) = archive(tmp_path)
    c = catalog(tmp_path)
    assert c.detail(key)["item"]["key"] == key
    shutil.copytree(folder, folder.with_name("copy"))
    assert c.listing()["warnings"]
    with pytest.raises(KeyError):
        c.data(key)
    (folder / "comparison.json").write_text("{}", encoding="utf-8")
    assert c.listing()["warnings"]
    assert c.detail(key)["item"]["label"] is None


@pytest.mark.parametrize("field", ["close", "next_bps"])
def test_corrupt_rows_cannot_reconnect_by_id(tmp_path, field):
    _, out, _, (_, key, simulation) = archive(tmp_path)
    c = catalog(tmp_path)
    assert c.data(key)["forecasts"]
    path = out / "forecast.json"
    payload = json.loads(path.read_bytes())
    payload["candles" if field == "close" else "forecasts"][0][field] = 0.1
    write(path, payload)
    with pytest.raises(ValueError):
        c.data(key)
    assert c.listing()["warnings"]
    assert c.detail(simulation)["item"]["parent"] is None


@pytest.fixture
def unfinished(tmp_path):
    config = {"algorithm": "lstm", "plan": {"study": {"symbol": "SBER"}}}
    sig = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    folder = tmp_path / "training" / "example"
    write(
        folder / "run.json",
        dict(id=uuid4().hex, config=config, signature=sig),
    )
    return folder


def test_unfinished_run_is_not_automatically_running(tmp_path, unfinished):
    c = catalog(tmp_path)
    [item] = c.listing()["items"]
    assert item["type"] == "train" and item["status"] == "unknown"
    assert item["warnings"]
    assert c.data(item["key"])["forecasts"] == []
    assert [p.name for p in unfinished.iterdir()] == ["run.json"]
    stale = unfinished / ".training.lock"
    stale.write_bytes(b"stale")
    assert c.listing()["items"][0]["status"] == "unknown"
    assert stale.read_bytes() == b"stale"


@pytest.mark.skipif(
    sys.platform not in {"win32", "linux"}, reason="Нет read-only проверки блокировки"
)
def test_held_training_lock_is_observed_without_changing_it(tmp_path, unfinished):
    c = catalog(tmp_path)
    [original] = c.listing()["items"]
    lock = unfinished / ".training.lock"
    with FileLock(lock, timeout=0):
        [live] = c.listing()["items"]
        assert live["status"] == "running" and not live["warnings"]
        assert live["updated_artifact"] == "run.json"
        ckpt = unfinished / "p_buy" / "last.ckpt"
        ckpt.parent.mkdir()
        ckpt.write_bytes(b"not a pickle")
        stamp = int((unfinished / "run.json").stat().st_mtime) + 10
        os.utime(ckpt, (stamp, stamp))
        current = c.detail(original["key"])["item"]
        assert current["updated_artifact"] == "p_buy/last.ckpt"
        assert datetime.fromisoformat(current["updated_at"]).timestamp() == stamp
        assert current["status"] == "running"
        with pytest.raises(Timeout), FileLock(lock, timeout=0):
            pytest.fail("Просмотр не должен снимать чужую блокировку.")
    assert c.detail(original["key"])["item"]["status"] == "unknown"
    assert c.listing()["items"][0]["status"] == "unknown"
    with FileLock(lock, timeout=0):
        pass


def test_no_simulations_required_and_unavailable_parent_does_not_hide_forecast(
    tmp_path,
):
    model, _, folder, (train, forecast, _) = archive(tmp_path)
    folder.rename(tmp_path / "moved")
    c = catalog(tmp_path)
    assert {i["key"] for i in c.listing()["items"]} == {train, forecast}
    path = model / "model.json"
    original = json.loads(path.read_bytes())
    write(path, original | {"history_sha256": "f" * 64})
    c.listing()
    assert c.detail(forecast)["item"]["parent"] is None
    write(path, original | {"api_key": "must-not-appear"})
    listing = c.listing()
    assert "must-not-appear" not in json.dumps(listing)
    assert listing["warnings"]
    assert [i["key"] for i in listing["items"]] == [forecast]
    assert c.data(forecast)["candles"]


def test_hidden_and_linked_folders_are_excluded(tmp_path, monkeypatch):
    model, _, folder, (_, _, simulation) = archive(tmp_path)
    c = catalog(tmp_path)
    assert c.detail(simulation)["item"]["key"] == simulation
    model.rename(model.with_name(".partial"))
    # Не требуем прав на создание симлинков Windows.
    monkeypatch.setattr(type(folder), "is_junction", lambda p: p == folder)
    with pytest.raises(ValueError):
        c.detail(simulation)
    assert c.listing()["items"] == []
