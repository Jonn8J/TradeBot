"""Выгрузить локальную базу PostgreSQL в переносимый дамп."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import URL
from sqlalchemy.exc import SQLAlchemyError

from Database.create_db import DATABASE_DIR, add_database_argument, local_database_url
from Database.start_db import executable, find_postgres_bin, local_settings

DEFAULT_DUMP = DATABASE_DIR / "backups" / "tradebot.dump"


def run_utility(binary: str, *args: str | Path, url: URL) -> None:
    """Запустить pg_dump или pg_restore той же версии, что и кластер."""
    bin_dir = find_postgres_bin(local_settings(url.database))
    command = [
        str(executable(bin_dir, binary)),
        "-h",
        url.host,
        "-p",
        str(url.port),
        "-U",
        url.username,
        "--no-password",
        *(str(arg) for arg in args),
    ]
    # Передаём пароль только дочернему процессу, без аргументов командной строки.
    environment = {**os.environ, "PGPASSWORD": url.password}
    process = subprocess.run(command, env=environment, check=False)
    if process.returncode:
        raise ValueError(f"{binary} завершился с кодом {process.returncode}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_database_argument(parser)
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_DUMP, help="Путь к новому файлу дампа"
    )
    args = parser.parse_args()
    try:
        output = args.output.resolve()
        if output.exists():
            raise ValueError(
                f"Файл {output} уже есть. Задай новый путь через --output."
            )
        url = local_database_url(args.database, create=False)
        output.parent.mkdir(parents=True, exist_ok=True)
        # Неудачный pg_dump оставит только временный файл. Готовый дамп публикуем после успеха.
        with TemporaryDirectory(prefix=".backup-", dir=output.parent) as temporary:
            draft = Path(temporary) / output.name
            run_utility(
                "pg_dump",
                "--format=custom",
                "--no-acl",
                "--file",
                draft,
                url.database,
                url=url,
            )
            if sys.platform == "win32":
                draft.rename(output)
            else:
                # В POSIX rename заменяет существующий файл. Hard link оставит его на месте.
                output.hardlink_to(draft)
    except SQLAlchemyError:
        print("Проверь TRADEBOT_DATABASE_URL в backend/Database/.env.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Дамп сохранён в {output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
