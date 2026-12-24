"""Восстановить дамп PostgreSQL в пустую локальную базу TradeBot."""

import argparse
import sys
from pathlib import Path

import psycopg
from sqlalchemy import URL
from sqlalchemy.exc import SQLAlchemyError

from Database.backup_db import DEFAULT_DUMP, run_utility
from Database.create_db import add_database_argument, local_database_url


def require_empty_database(url: URL) -> None:
    # Даже таблица без строк означает, что схема уже занята.
    with psycopg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=url.database,
        connect_timeout=5,
    ) as database:
        occupied = database.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM pg_namespace
                WHERE left(nspname, 3) <> 'pg_' AND nspname NOT IN ('public', 'information_schema')
            ) OR EXISTS (
                SELECT 1 FROM pg_class WHERE relnamespace = 'public'::regnamespace
            ) OR EXISTS (
                SELECT 1 FROM pg_proc WHERE pronamespace = 'public'::regnamespace
            ) OR EXISTS (
                SELECT 1 FROM pg_type WHERE typnamespace = 'public'::regnamespace
            ) OR EXISTS (
                SELECT 1 FROM pg_extension WHERE extname <> 'plpgsql'
            )
            """
        ).fetchone()[0]
    if occupied:
        raise ValueError(
            f"База {url.database} уже содержит объекты. Для восстановления укажи новую базу через --database."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_database_argument(parser)
    parser.add_argument(
        "dump", type=Path, nargs="?", default=DEFAULT_DUMP, help="Путь к файлу дампа"
    )
    args = parser.parse_args()
    try:
        dump = args.dump.resolve()
        if not dump.is_file():
            raise ValueError(f"Дамп не найден. Укажи путь к файлу. Ожидался {dump}.")
        url = local_database_url(args.database)
        require_empty_database(url)
        # Переносим схему и данные целиком. При ошибке PostgreSQL откатит восстановление.
        run_utility(
            "pg_restore",
            "--no-owner",
            "--no-acl",
            "--single-transaction",
            "--dbname",
            url.database,
            dump,
            url=url,
        )
    except (psycopg.Error, SQLAlchemyError):
        print(
            "Не удалось проверить или открыть целевую базу. Проверь локальное подключение.",
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Дамп {dump.name} восстановлен в локальную базу {url.database}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
