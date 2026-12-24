"""Сверка кнопок редакторов и работы с пустым хранилищем."""

import json
from pathlib import Path
from xml.etree import ElementTree

import pytest

from launchers import view

ROOT = Path(__file__).resolve().parents[2]


def test_buttons_use_same_files_and_arguments():
    vscode = json.loads((ROOT / ".vscode/launch.json").read_text(encoding="utf-8"))
    by_name = {c["name"]: c for c in vscode["configurations"]}
    files = sorted((ROOT / ".run").glob("B0*.run.xml"))
    assert len(files) == 5
    for path in files:
        config = ElementTree.parse(path).find("configuration")
        params = {o.get("name"): o.get("value") for o in config.findall("option")}
        command = by_name[config.get("name")]
        script = params["SCRIPT_NAME"].removeprefix("$PROJECT_DIR$/")
        # PyCharm дописывает локальный модуль после Run. Общая конфигурация
        # в Git по-прежнему должна работать при любом имени папки.
        if config.find("module") is not None:
            import subprocess

            saved = subprocess.check_output(
                ["git", "show", f":.run/{path.name}"], cwd=ROOT
            )
            assert ElementTree.fromstring(saved).find("configuration/module") is None
        assert params["MODULE_MODE"] == "false"
        assert (ROOT / script).is_file()
        assert command["program"] == "${workspaceFolder}/" + script
        assert command["args"] == params["PARAMETERS"].split()


def test_demo_is_separate_and_user_data_takes_priority(tmp_path):
    demo = ROOT / "demo/example.zip"
    if not demo.is_file():
        pytest.skip("В данной сборке нет примера")
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo/example.zip").write_bytes(demo.read_bytes())
    root = tmp_path / "comparisons"
    for _ in range(2):
        sample = view.viewer_root(root, tmp_path)
        assert sample == tmp_path / ".local/demo"
        assert len(list(sample.glob("*/manifest.json"))) == 1
        assert not root.exists()
    (root / "001").mkdir(parents=True)
    (root / "001/manifest.json").touch()
    assert view.viewer_root(root, tmp_path) == root


def test_second_viewer_cannot_serve_another_catalog_on_same_port(tmp_path):
    from web.comparison import make_server

    with make_server(tmp_path, 0) as first:
        with pytest.raises(OSError):
            with make_server(tmp_path, first.server_port):
                pytest.fail("Два сервера заняли один порт")


def test_data_root_is_portable(tmp_path, monkeypatch):
    from launchers import storage

    project = tmp_path / "Проект с пробелами"
    (project / ".local").mkdir(parents=True)
    monkeypatch.setattr(storage, "PROJECT", project)
    monkeypatch.chdir(project / ".local")
    monkeypatch.delenv("TRADEBOT_DATA", raising=False)
    assert storage.data_root() == tmp_path / "TradeBotData"
    (project / ".local/data-root.txt").write_text(
        ".local/results", encoding="utf-8-sig"
    )
    assert storage.data_root() == project / ".local/results"
    monkeypatch.setenv("TRADEBOT_DATA", str(tmp_path / "custom"))
    assert storage.data_root() == tmp_path / "custom"


def test_restricted_parent_keeps_local_storage(tmp_path, monkeypatch):
    from launchers import storage

    project = tmp_path / "stand"
    project.mkdir()
    monkeypatch.setattr(storage, "PROJECT", project)
    monkeypatch.delenv("TRADEBOT_DATA", raising=False)
    mkdir = Path.mkdir

    def restricted(path, *args, **kwargs):
        if path == tmp_path / "TradeBotData":
            raise PermissionError
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", restricted)
        assert storage.data_root() == project / ".local/TradeBotData"
    assert storage.data_root() == project / ".local/TradeBotData"


def test_viewer_does_not_import_simulation():
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, launchers.view; assert 'simulation.engine' not in sys.modules",
        ],
        cwd=ROOT / "backend",
        check=True,
    )


def test_b03_discovers_original_and_repeated_forecasts(tmp_path, monkeypatch):
    from launchers.compare import choose

    model = tmp_path / "training" / "001"
    nested = model / "forecasts" / "november"
    nested.mkdir(parents=True)
    metadata = {
        "model": "LightGBM",
        "symbol": "SBER@MISX",
        "timeframe": "M15",
        "dates_msk_end_exclusive": [
            "2023-08-01",
            "2026-08-01",
            "2026-09-01",
            "2026-12-01",
        ],
    }
    files = [model / "forecast.json", nested / "forecast.json"]
    for file in files:
        file.write_text(json.dumps({"settings": metadata}), encoding="utf-8")
    answers = iter(["1", "2"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert [choose(tmp_path), choose(tmp_path)] == files
