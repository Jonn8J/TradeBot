"""Проверяем индекс отдельно от проверки содержимого пакетов."""

import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from web import comparison


def package(root, name, key):
    folder = root / name
    folder.mkdir()
    data = dict(id=key, title="Проверка", symbol="SBER", timeframe="M15", created_at="2026-12-01")
    (folder / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
    return folder


def test_catalog_recovers_and_never_chooses_between_duplicate_ids(tmp_path, monkeypatch):
    folder = package(tmp_path, "первый", "a")
    package(tmp_path, ".temp", "temp")
    invalid = package(tmp_path, "битый", "b") / "manifest.json"
    invalid.write_text("{", encoding="utf-8")
    index = comparison.Catalog(tmp_path)
    assert index.listing["invalid"] == 1
    assert index.paths == {"a": folder}
    package(tmp_path, "второй", "a")
    calls = []
    monkeypatch.setattr(comparison, "read_comparison", lambda path: calls.append(path) or {"id": "a"})
    assert index.get("a") == {"id": "a"}
    assert calls == [folder]
    index.refresh()
    assert index.listing["conflicts"] == 1
    with pytest.raises(KeyError):
        index.get("a")


def test_viewer_reads_one_id_and_rejects_replaced_package(tmp_path, monkeypatch):
    package(tmp_path, "пример", "key")
    monkeypatch.setattr(comparison, "read_comparison", lambda folder: {"id": "key"})
    with comparison.make_server(tmp_path, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=4) as page:
                assert b"TradeBot" in page.read()
            link = base + "/api/comparison?id=key"
            with urlopen(link, timeout=4) as response:
                assert json.load(response)["id"] == "key"
            monkeypatch.setattr(comparison, "read_comparison", lambda folder: {"id": "other"})
            with pytest.raises(HTTPError) as failed:
                urlopen(link, timeout=4)
            assert failed.value.code == 422
            with pytest.raises(HTTPError) as missing:
                urlopen(base + "/api/comparison?id=../x", timeout=4)
            assert missing.value.code == 404
        finally:
            server.shutdown()
            thread.join()


def test_standalone_viewer_does_not_expose_local_research(tmp_path):
    with comparison.make_server(tmp_path, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            for path, script in [("/", b"research.js"), ("/viewer", b"comparison.js")]:
                with urlopen(base + path, timeout=4) as response:
                    assert script in response.read()
            for path in ("/api/runs", "/api/studies", "/api/preparations"):
                with urlopen(base + path, timeout=4) as response:
                    assert json.load(response)["items"] == []
            with pytest.raises(HTTPError) as missing:
                urlopen(base + "/api/market", timeout=4)
            assert missing.value.code == 404
        finally:
            server.shutdown()
            thread.join()
