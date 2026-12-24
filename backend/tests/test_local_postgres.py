import socket
import sys
from dataclasses import replace
from os import getenv

import pytest

from Database import backup_db, restore_db, start_db


@pytest.mark.skipif(
    getenv("TRADEBOT_TEST_LOCAL_POSTGRES") != "1",
    reason="Для этой проверки нужны серверные утилиты PostgreSQL",
)
def test_local_database_can_be_declined_created_and_restarted(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(start_db, "DATABASE_DIR", tmp_path)
    monkeypatch.delenv("TRADEBOT_DATABASE_URL", raising=False)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    monkeypatch.setenv("TRADEBOT_LOCAL_POSTGRES_PORT", str(port))
    monkeypatch.setattr(sys, "argv", ["start_db", "--database", "tradebot_check"])
    config = start_db.local_settings("tradebot_check")

    monkeypatch.setattr("builtins.input", lambda _: "нет")
    assert start_db.main() == 0
    assert "отменено" in capsys.readouterr().out
    assert not config.home.exists()

    try:
        monkeypatch.setattr("builtins.input", lambda _: "да")
        assert start_db.main() == 0
        assert (
            f"База {config.name} запущена на 127.0.0.1:{port}"
            in capsys.readouterr().out
        )
        bin_dir = start_db.find_postgres_bin(config)
        assert (config.home / "postgres-bin").read_text(encoding="utf-8") == str(
            bin_dir
        )
        url = start_db.start_local_database(config)
        with start_db.connect(
            port, url.username, url.password, url.database
        ) as connection:
            connection.execute("CREATE TABLE restart_check (value integer)")
            connection.execute("INSERT INTO restart_check VALUES (7)")

        missing = replace(config, name="tradebot_missing")
        with pytest.raises(start_db.DatabaseMissing):
            start_db.start_local_database(missing)
        with pytest.raises(ValueError, match="Проверь пароль") as error:
            start_db.start_local_database(replace(config, password="wrong-password"))
        assert not isinstance(error.value, start_db.DatabaseMissing)

        pg_ctl = start_db.executable(bin_dir, "pg_ctl")
        assert (
            start_db.cluster_command(
                pg_ctl, "stop", "-D", str(config.data), "-m", "fast", "-w"
            )
            == 0
        )
        monkeypatch.setattr(
            "builtins.input",
            lambda _: pytest.fail("Готовая база должна запуститься сразу."),
        )
        assert start_db.main() == 0
        with start_db.connect(
            port, url.username, url.password, url.database
        ) as connection:
            assert connection.execute("SELECT value FROM restart_check").fetchone() == (
                7,
            )

        dump = tmp_path / "local.dump"
        monkeypatch.setattr(
            sys, "argv", ["backup_db", "--database", config.name, "--output", str(dump)]
        )
        assert backup_db.main() == 0
        assert backup_db.main() == 1
        restored = "tradebot_restore"
        monkeypatch.setattr(
            sys, "argv", ["restore_db", "--database", restored, str(dump)]
        )
        assert restore_db.main() == 0
        with start_db.connect(port, url.username, url.password, restored) as connection:
            assert connection.execute("SELECT value FROM restart_check").fetchone() == (
                7,
            )
    finally:
        if (config.data / "postmaster.pid").is_file():
            pg_ctl = start_db.executable(start_db.find_postgres_bin(config), "pg_ctl")
            assert (
                start_db.cluster_command(
                    pg_ctl, "stop", "-D", str(config.data), "-m", "fast", "-w"
                )
                == 0
            )
