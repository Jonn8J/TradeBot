"""Проверки переноса между независимыми каталогами, без подключения к БД."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest

from results.packages import (
    export_package,
    import_package,
    read_comparison,
    save_comparison,
)


@pytest.fixture
def comparison():
    at = "2026-09-01T10:15:00+03:00"
    return {
        "id": uuid4().hex,
        "title": "Сравнение выходов",
        "symbol": "SBER@MISX",
        "timeframe": "M15",
        "source": "fixture",
        "created_at": at,
        "settings": {},
        "candles": [{"at": at, "open": 1, "low": 1, "high": 1, "close": 1, "volume": 5}],
        "forecasts": [{"at": at, "p_buy": 0.1, "next_bps": -3}],
        "runs": [
            {
                "name": f"Буфер {buffer}",
                "metrics": {"ending_equity": 1000},
                "settings": {"buffer": buffer},
                "decisions": [{"at": at, "signal": "HOLD", "action": "HOLD", "equity": 1000}],
            }
            for buffer in (0, 5)
        ],
    }


def test_move_view_without_machine_settings_or_number_dependency(tmp_path, comparison):
    source = save_comparison(tmp_path / "source", comparison)
    assert source.name.startswith("001_SBER_M15_")
    (source / ".env").write_text("PRIVATE")
    archive = tmp_path / "view.zip"
    export_package(source, archive)
    with ZipFile(archive) as packet:
        assert sorted(packet.namelist()) == ["comparison.json", "manifest.json"]
    with pytest.raises(FileExistsError):
        export_package(source, archive)

    target = tmp_path / "target"
    save_comparison(target, comparison | {"id": uuid4().hex})
    folder = import_package(archive, target)
    assert folder.name.startswith("002_")
    assert read_comparison(folder) == comparison
    folder = folder.rename(target / "перенесённое сравнение")
    assert import_package(archive, target) == folder
    with pytest.raises(ValueError, match="Конфликт"):
        save_comparison(target, comparison | {"title": "Другая запись"})
    assert read_comparison(folder) == comparison


def test_concurrent_save_publishes_one_complete_folder(tmp_path, comparison):
    with ThreadPoolExecutor(max_workers=2) as pool:
        folders = list(pool.map(lambda _: save_comparison(tmp_path, comparison), range(2)))
    assert folders[0] == folders[1]
    assert read_comparison(folders[0]) == comparison
    assert len(list(tmp_path.glob("*/comparison.json"))) == 1


def test_interrupted_publish_can_be_retried(tmp_path, comparison, monkeypatch):
    def interrupted(*args):
        raise OSError("no space")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupted)
        with pytest.raises(OSError, match="no space"):
            save_comparison(tmp_path, comparison)
    assert not list(tmp_path.glob("*/comparison.json"))
    assert read_comparison(save_comparison(tmp_path, comparison)) == comparison


def test_invalid_checksum_or_wrong_id_is_not_a_valid_package(tmp_path, comparison):
    folder = save_comparison(tmp_path, comparison)
    meta = folder / "manifest.json"
    original = json.loads(meta.read_bytes())
    meta.write_text(json.dumps(original | {"id": uuid4().hex}))
    with pytest.raises(ValueError):
        read_comparison(folder)
    meta.write_text(json.dumps(original))
    (folder / "comparison.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="SHA-256"):
        export_package(folder, tmp_path / "broken.zip")


def test_reject_extra_zip_paths_before_publishing(tmp_path, comparison):
    source = save_comparison(tmp_path / "source", comparison)
    archive = tmp_path / "test.zip"
    export_package(source, archive)
    with ZipFile(archive, "a") as packet:
        packet.writestr("../out.txt", "fake")
    with pytest.raises(ValueError, match="состав"):
        import_package(archive, tmp_path / "target")
    assert not (tmp_path / "out.txt").exists()
    assert not (tmp_path / "target").exists()


def test_reject_secrets_in_settings(tmp_path, comparison):
    comparison["settings"]["token"] = "PRIVATE"
    with pytest.raises(ValueError, match="приватное"):
        save_comparison(tmp_path, comparison)


@pytest.mark.parametrize("defect", ["missing", "foreign", "single"])
def test_reject_incomplete_comparison(tmp_path, comparison, defect):
    if defect == "missing":
        comparison["runs"][0]["decisions"].clear()
    elif defect == "foreign":
        comparison["forecasts"][0]["at"] = "2026-09-01T10:30:00+03:00"
    else:
        comparison["runs"].pop()
    with pytest.raises(ValueError):
        save_comparison(tmp_path, comparison)


def test_standalone_view_escapes_text(tmp_path, comparison):
    from web.export_html import export_html

    comparison["title"] = "</script><i>пример</i>"
    folder = save_comparison(tmp_path / "source", comparison)
    page = tmp_path / "stand.html"
    export_html(folder, page)
    html = page.read_text(encoding="utf-8")
    assert comparison["title"] not in html
    assert 'id="snapshot"' in html and r"\u003c/script>" in html
    assert 'src="/comparison.js"' not in html and 'href="/comparison.css"' not in html
    with pytest.raises(FileExistsError):
        export_html(folder, page)


@pytest.mark.parametrize(("path", "value"), [
    (("candles", 0, "volume"), False),
    (("forecasts", 0, "next_bps"), "1.5"),
    (("runs", 0, "decisions", 0, "equity"), None),
    (("runs", 0, "metrics", "ending_equity"), 10 ** 400),
    (("settings", "model", "metrics"), []),
    (("settings", "model", "metrics", "mae_bps"), "8.4"),
    (("settings", "model", "metrics", "brier"), True),
    (("settings", "model", "features"), "close"),
])
def test_bad_view_values_rejected_before_save(tmp_path, comparison, path, value):
    comparison["settings"]["model"] = {"metrics": {}}
    node = comparison
    for part in path[:-1]:
        node = node[part]
    node[path[-1]] = value
    with pytest.raises(ValueError, match=path[-1]):
        save_comparison(tmp_path, comparison)
    assert not list(tmp_path.iterdir())


def test_bad_metric_rejected_on_import_even_with_matching_checksum(tmp_path, comparison):
    import hashlib

    folder = save_comparison(tmp_path / "source", comparison)
    comparison["settings"]["model"] = {"metrics": {"mae_bps": "8.4"}}
    body = json.dumps(comparison).encode()
    manifest = json.loads((folder / "manifest.json").read_bytes())
    manifest["sha256"] = hashlib.sha256(body).hexdigest()
    archive = tmp_path / "bad.zip"
    with ZipFile(archive, "w") as packet:
        packet.writestr("manifest.json", json.dumps(manifest))
        packet.writestr("comparison.json", body)
    with pytest.raises(ValueError, match="mae_bps"):
        import_package(archive, tmp_path / "target")
    assert not (tmp_path / "target").exists()


@pytest.mark.parametrize("selection", ["best_iteration", "best_epoch"])
def test_training_statistics_round_trip(tmp_path, comparison, selection):
    task = {selection: 1, "history": [{"train": 0.1, "validation": 0.2}]}
    comparison["settings"]["model"] = {
        "tasks": {"p_buy": task, "next_bps": task},
        "metrics": {"distribution": {
            "p_buy": {"min": 0.1, "max": 0.1, "mean": 0.1, "std": 0},
            "next_bps": {"min": -3, "max": -3, "mean": -3, "std": 0},
        }},
    }
    assert read_comparison(save_comparison(tmp_path, comparison)) == comparison


@pytest.mark.parametrize(("field", "value"), [
    ("best_epoch", 0), ("best_epoch", 2), ("best_epoch", True),
    ("history", []), ("history", {}), ("history", [{"train": 1.0}]),
    ("validation", "0.2"), ("train", False),
    ("std", -1.0), ("max", "3"), ("min", None), ("mean", True),
])
def test_invalid_training_statistics_rejected(tmp_path, comparison, field, value):
    step = {"train": 1.0, "validation": 1.2}
    task = {"best_epoch": 1, "history": [step]}
    stats = {"min": -3, "max": -3, "mean": -3, "std": 0}
    comparison["settings"]["model"] = {
        "tasks": {"p_buy": task},
        "metrics": {"distribution": {"next_bps": stats}},
    }
    target = next(item for item in (task, step, stats) if field in item)
    target[field] = value
    with pytest.raises(ValueError, match=field):
        save_comparison(tmp_path, comparison)
