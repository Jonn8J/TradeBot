"""Создание локальной базы PostgreSQL и подключение приложения."""

import argparse
import hashlib
import os
import secrets
import shutil
import sys
from os import getenv
from pathlib import Path
from platform import machine
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

import psycopg
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from filelock import FileLock, Timeout
from psycopg import sql
from sqlalchemy import URL, create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from Database.start_db import (
    ADMIN_USER,
    APP_USER,
    DATABASE,
    DATABASE_DIR,
    HOST,
    DatabaseMissing,
    LocalDatabase,
    PostgresBinariesMissing,
    add_database_argument,
    cluster_command,
    configured_url,
    connect,
    database_url,
    executable,
    find_postgres_bin,
    local_settings,
    read_password,
    start_cluster,
    start_local_database,
    uses_local_postgres,
)

WINDOWS_POSTGRES_MAJOR = "18"
ARCHIVE = "postgresql-18.7-2-windows-x64-binaries.zip"
ARCHIVE_URL = f"https://get.enterprisedb.com/postgresql/{ARCHIVE}"
ARCHIVE_HASH = "74f3740a2e7844118857f297c2067d226f8f2b0652de96022ce54bb27cd60a79"


def install_windows_postgres(home: Path) -> None:
    if (home / "pgsql").exists():
        raise ValueError(f"Проверь установленный PostgreSQL в {home / 'pgsql'}.")
    cached = home / ARCHIVE
    with TemporaryDirectory(prefix="postgres-install-", dir=home) as temporary:
        temporary = Path(temporary)
        archive = cached if cached.is_file() else temporary / ARCHIVE
        if archive != cached:
            print(
                "Первый запуск скачивает PostgreSQL для Windows (~390 МБ).", flush=True
            )
            with (
                urlopen(ARCHIVE_URL, timeout=60) as source,
                archive.open("wb") as output,
            ):
                shutil.copyfileobj(source, output)
        with archive.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != ARCHIVE_HASH:
                raise ValueError("Контрольная сумма архива PostgreSQL не совпала.")
        with ZipFile(archive) as bundle:
            # Для запуска нужны только серверные файлы. Архив включает и pgAdmin.
            server_files = (
                name
                for name in bundle.namelist()
                if name.startswith(("pgsql/bin/", "pgsql/lib/", "pgsql/share/"))
            )
            bundle.extractall(temporary, members=server_files)
        if not (temporary / "pgsql" / "bin" / "pg_ctl.exe").is_file():
            raise ValueError(
                "В архиве PostgreSQL не найдены исполняемые файлы сервера."
            )
        (temporary / "pgsql").rename(home / "pgsql")


def create_password(path: Path, fallback: str | None = None) -> str:
    if path.is_file():
        return read_password(path)
    password = fallback if fallback is not None else secrets.token_hex(24)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(password + "\n")
    return password


def create_database(config: LocalDatabase, password: str, admin_path: Path) -> None:
    try:
        with connect(config.port, APP_USER, password, config.name):
            return
    except psycopg.OperationalError:
        pass
    try:
        with connect(
            config.port, ADMIN_USER, read_password(admin_path), "postgres"
        ) as admin:
            if not admin.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_USER,)
            ).fetchone():
                admin.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(APP_USER),
                        sql.Literal(password),
                    )
                )
            if not admin.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (config.name,)
            ).fetchone():
                admin.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(config.name),
                        sql.Identifier(APP_USER),
                    )
                )
        with connect(config.port, APP_USER, password, config.name):
            pass
    except psycopg.Error:
        raise ValueError(
            f"Не удалось создать или открыть {config.name}. Проверь локальные настройки и пароль."
        ) from None


def initialize_cluster(config: LocalDatabase, bin_dir: Path, admin_path: Path) -> None:
    print("Создаю каталог данных PostgreSQL.", flush=True)
    # Переносим каталог на постоянное место после успешного initdb.
    with TemporaryDirectory(prefix="postgres-init-", dir=config.home) as temporary:
        pending = Path(temporary) / "pgdata"
        result = cluster_command(
            executable(bin_dir, "initdb"),
            "-D",
            str(pending),
            "-U",
            ADMIN_USER,
            "--auth=scram-sha-256",
            f"--pwfile={admin_path}",
            "--encoding=UTF8",
            "--locale=C",
            timeout=120,
        )
        if result:
            raise ValueError(
                f"Инициализация PostgreSQL завершилась с кодом {result}. Проверь {config.data}."
            )
        if config.data.exists():
            config.data.rmdir()
        pending.rename(config.data)


def create_local_database(config: LocalDatabase) -> URL:
    """Подготовить кластер и создать базу приложения, если её ещё нет."""
    if os.name == "posix" and os.getuid() == 0:
        raise ValueError(
            "Локальный PostgreSQL нужно запускать от обычного пользователя."
        )
    config.home.mkdir(parents=True, exist_ok=True)
    app_path = config.home / "postgres-app-password"
    admin_path = config.home / "postgres-admin-password"
    try:
        with FileLock(config.home / "postgres.lock", timeout=180):
            major = config.major
            if major is None and config.data.exists() and any(config.data.iterdir()):
                raise ValueError(
                    f"Найден непустой каталог без PG_VERSION. Проверь {config.data}."
                )
            try:
                bin_dir = find_postgres_bin(config)
            except PostgresBinariesMissing:
                if (
                    sys.platform != "win32"
                    or machine().upper() not in {"AMD64", "X86_64"}
                    or config.bin_dir is not None
                    or major not in {None, WINDOWS_POSTGRES_MAJOR}
                ):
                    raise
                install_windows_postgres(config.home)
                bin_dir = find_postgres_bin(config)
            if major is None:
                create_password(admin_path)
                password = create_password(app_path, config.password)
                initialize_cluster(config, bin_dir, admin_path)
            else:
                password = (
                    config.password
                    if config.password is not None
                    else read_password(app_path)
                )
            start_cluster(config, bin_dir)
            create_database(config, password, admin_path)
            if not app_path.is_file():
                create_password(app_path, password)
            # Запоминаем установку, которой создали и запустили этот кластер.
            (config.home / "postgres-bin").write_text(str(bin_dir), encoding="utf-8")
    except Timeout:
        raise ValueError("Другой запуск ещё подготавливает PostgreSQL.") from None
    return database_url(config, password)


def local_database_url(database: str, *, create: bool = True) -> URL:
    """Подготовить подключение к локальной базе для выгрузки и восстановления."""
    return connect_local_database(local_settings(database), create=create)


def connect_local_database(config: LocalDatabase, *, create: bool = True) -> URL:
    try:
        return start_local_database(config)
    except (DatabaseMissing, PostgresBinariesMissing):
        if not create:
            raise
        return create_local_database(config)


def make_engine() -> Engine:
    """Выбрать сервер для загрузчика и бэктеста и подготовить подключение."""
    settings = dotenv_values(DATABASE_DIR / ".env")
    config = local_settings(DATABASE, settings)
    url = configured_url(settings)
    # Сначала проверяем явный URL, затем настройки Docker и в конце .local.
    if url:
        if (
            url.database == DATABASE
            and uses_local_postgres(url, config.port)
            and (config.major is not None or sys.platform == "win32")
        ):
            url = connect_local_database(config)
        else:
            url = url.set(drivername="postgresql+psycopg")
    else:
        password = getenv("TRADEBOT_POSTGRES_PASSWORD") or settings.get(
            "TRADEBOT_POSTGRES_PASSWORD"
        )
        if password:
            url = URL.create(
                "postgresql+psycopg", APP_USER, password, HOST, 5433, DATABASE
            )
        else:
            url = connect_local_database(config)
    return create_engine(url, connect_args={"connect_timeout": 5}, hide_parameters=True)


def migrate(engine: Engine) -> None:
    config = Config()
    config.set_main_option(
        "script_location", str(DATABASE_DIR / "migrations").replace("%", "%%")
    )
    with engine.begin() as connection:
        # Загрузчик и стенд могут стартовать вместе. Миграции применяем по очереди.
        connection.execute(text("SELECT pg_advisory_xact_lock(643188227)"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Создать локальную базу PostgreSQL для TradeBot."
    )
    add_database_argument(parser)
    args = parser.parse_args()
    try:
        config = local_settings(args.database)
        url = create_local_database(config)
    except SQLAlchemyError:
        print("Проверь TRADEBOT_DATABASE_URL в backend/Database/.env.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(
        f"Локальная база {url.database} готова на {url.host}:{url.port}. Каталог данных: {config.data}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
