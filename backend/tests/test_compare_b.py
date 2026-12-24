"""От свечи до ZIP и обратно, без обучения и подключения к PostgreSQL."""

import hashlib
import json
from datetime import datetime, timedelta

import pytest
import yaml

from experiments.compare import DEFAULT_CONFIG, candles_from, compare, run
from results.packages import export_package, import_package, read_comparison


@pytest.fixture
def sample():
    start = datetime.fromisoformat("2026-11-30T09:00:00+03:00")
    times = [(start + timedelta(minutes=15 * i)).isoformat() for i in range(10)]
    rows = [
        dict(at=at, open=100, high=101, low=99, close=100, volume=10) for at in times
    ]
    forecasts = [dict(at=t, p_buy=0.8, next_bps=-3) for t in times[7:]]
    digest = hashlib.sha256(
        json.dumps(forecasts, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    data = dict(
        symbol="SBER@MISX",
        timeframe="M15",
        source="fixture",
        candles=rows,
        forecasts=forecasts,
        settings=dict(
            symbol="SBER@MISX",
            model="Example",
            timeframe="M15",
            test_sha256=candles_from(rows)[1],
            forecasts_sha256=digest,
            tasks={"p_buy": {"horizon": 4}, "next_bps": {"horizon": 1}},
            dates_msk_end_exclusive=["2023-08-01", "2026-08-01", "2026-11-30", "2026-12-01"],
            lookback=8,
            entry_msk=["10:00", "17:00"],
            metrics={"decisions": 3},
            entry_threshold=0.7,
            roundtrip_bps=17,
        ),
    )
    config = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["last_close"] = times[-1]
    return data, config


def test_three_curves_survive_transfer(sample, tmp_path):
    payload, config = sample
    forecast = tmp_path / "forecast.json"
    forecast.write_text(json.dumps(payload), encoding="utf-8")
    settings = tmp_path / "test.yaml"
    settings.write_text(yaml.safe_dump(config), encoding="utf-8")
    original = run(forecast, tmp_path / "local", settings)
    archive = tmp_path / "view.zip"
    export_package(original, archive)
    transferred = import_package(archive, tmp_path / "other")
    result = read_comparison(transferred)
    assert result == read_comparison(original)
    first, second, hold = result["runs"]
    assert first["decisions"][8]["action"] == "SELL"
    assert second["decisions"][8]["action"] == "HOLD"
    assert (
        second["metrics"]["technical_closes"]
        == hold["metrics"]["technical_closes"]
        == 1
    )
    assert first["metrics"]["technical_closes"] == 0


@pytest.mark.parametrize(
    "problem", ["forecast", "time", "future", "bar", "end", "unknown"]
)
def test_protocol_mismatch_is_rejected(sample, problem):
    data, config = sample
    if problem == "forecast":
        data["forecasts"][0]["p_buy"] = 0.9
    elif problem == "time":
        data["forecasts"][0]["at"] = data["candles"][6]["at"]
    elif problem == "future":
        data["forecasts"][0]["actual_next_bps"] = 20
    elif problem == "bar":
        data["candles"][0]["volume"] += 1
    elif problem == "end":
        config["period_end"] = "2027-01-01T00:00:00+03:00"
    else:
        config["lots"] = 10
    with pytest.raises(ValueError):
        compare(data, config, "test")


def test_november_only_cannot_represent_three_months(sample):
    data, config = sample
    data["settings"]["dates_msk_end_exclusive"] = [
        "2023-08-01", "2026-08-01", "2026-09-01", "2026-12-01",
    ]
    with pytest.raises(ValueError, match="2026-09, 2026-10"):
        compare(data, config, "test")


@pytest.mark.parametrize("dates", [
    None,
    ["2026-12-01"],
    ["2023-08-01", "2026-08-01", "2026-08-01", "2026-12-01"],
    ["2023-08-01", "2026-11-30", "2026-11-29", "2026-12-01"],
    ["2023-08-01", "2026-08-01", "2026-11-30", "2026-12-01T00:00:00"],
])
def test_invalid_dates_are_rejected_even_for_old_forecasts(sample, dates):
    data, config = sample
    data["settings"]["dates_msk_end_exclusive"] = dates
    with pytest.raises(ValueError, match="дат|Дат"):
        compare(data, config, "test")


def test_legacy_forecast_warns_about_missing_checksum(sample):
    data, config = sample
    data["settings"].pop("forecasts_sha256")
    with pytest.warns(UserWarning, match="без контрольной суммы"):
        assert len(compare(data, config, "test")["runs"]) == 3


@pytest.fixture
def version_two(sample):
    data, config = sample
    data["settings"].update(
        id="a" * 32,
        forecast_version=2,
        forecast_id="b" * 32,
        training_symbol="GAZP@MISX",
        validation_end_msk_exclusive="2026-09-01",
    )
    return data, config


@pytest.mark.parametrize("field,value", [
    ("forecast_version", 3),
    ("forecast_version", None),
    ("forecast_id", "abc"),
    ("validation_end_msk_exclusive", "2026-12-01"),
    ("validation_end_msk_exclusive", "2026-08-01"),
    ("training_symbol", ""),
    ("forecasts_sha256", None),
])
def test_invalid_passport(version_two, field, value):
    data, config = version_two
    if value is None:
        del data["settings"][field]
    else:
        data["settings"][field] = value
    with pytest.raises(ValueError):
        compare(data, config, "test")


def test_default_config_uses_new_period_without_accepting_truncation(version_two, tmp_path):
    data, config = version_two
    forecast = tmp_path / "forecast.json"
    forecast.write_text(json.dumps(data), encoding="utf-8")
    # Файл оборвался до полуночи. С явным последним закрытием запуск допустим.
    with pytest.raises(ValueError):
        run(forecast, tmp_path / "local")
    custom = tmp_path / "custom.yaml"
    custom.write_text(yaml.safe_dump(config), encoding="utf-8")
    run(forecast, tmp_path / "local", custom)

    # Переносим десять свечей на другой день, последняя заканчивается в полночь.
    stop = datetime.fromisoformat("2026-11-02T00:00:00+03:00")
    meta = data["settings"]
    meta["dates_msk_end_exclusive"][2:] = ["2026-11-01", "2026-11-02"]
    for i, row in enumerate(reversed(data["candles"])):
        row["at"] = (stop - timedelta(minutes=15 * i)).isoformat()
    for prediction, bar in zip(data["forecasts"], data["candles"][7:], strict=True):
        prediction["at"] = bar["at"]
    meta["test_sha256"] = candles_from(data["candles"])[1]
    meta["forecasts_sha256"] = hashlib.sha256(
        json.dumps(data["forecasts"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    forecast.write_text(json.dumps(data), encoding="utf-8")
    report = read_comparison(run(forecast, tmp_path / "local"))
    assert report["settings"]["model"] == meta
    for field in ("last_close", "period_end"):
        assert report["settings"]["execution"][field] == stop.isoformat()


def test_other_symbol_needs_lot_size(version_two,tmp_path):
    data,_=version_two
    data["symbol"]=data["settings"]["symbol"]="VTBR@MISX"
    path=tmp_path/"forecast.json"
    path.write_text(json.dumps(data),encoding="utf-8")
    with pytest.raises(ValueError,match="lot-size"):
        run(path,tmp_path/"comparison")
