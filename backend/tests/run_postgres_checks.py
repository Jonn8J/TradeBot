"""Запуск pytest с отдельным временным PostgreSQL. Рабочая БД не используется."""

import os
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from Database.create_db import create_local_database
from Database.start_db import (
    DATABASE_DIR,
    LocalDatabase,
    cluster_command,
    executable,
    find_postgres_bin,
    local_settings,
)


def main():
    # Только серверные утилиты общие с рабочей установкой. Данные и пароли одноразовые.
    binaries = find_postgres_bin(local_settings("tradebot_test", {}))
    root = DATABASE_DIR.parents[1]
    with TemporaryDirectory(prefix="pg-test-", dir=root / ".local") as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        db = LocalDatabase(Path(tmp), "tradebot_test", port, bin_dir=binaries)
        try:
            url = create_local_database(db)
            env = dict(
                os.environ,
                TRADEBOT_TEST_LOCAL_POSTGRES="1",
                TRADEBOT_POSTGRES_BIN=str(binaries),
                TRADEBOT_TEST_DATABASE_URL=url.render_as_string(hide_password=False),
            )
            env.pop("TRADEBOT_DATABASE_URL", None)
            args = sys.argv[1:] or ["backend/tests"]
            return subprocess.call(
                [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-rs", *args],
                env=env,
                cwd=root,
            )
        finally:
            if (db.data / "postmaster.pid").exists():
                if cluster_command(
                    executable(binaries, "pg_ctl"),
                    "stop",
                    "-D",
                    str(db.data),
                    "-m",
                    "fast",
                    "-w",
                ):
                    raise RuntimeError("Не удалось остановить тестовый PostgreSQL.")


if __name__ == "__main__":
    (DATABASE_DIR.parents[1] / ".local").mkdir(exist_ok=True)
    raise SystemExit(main())
