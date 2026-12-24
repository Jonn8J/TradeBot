"""Запуск существующей локальной базы PostgreSQL."""

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from os import getenv
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from filelock import FileLock, Timeout
from sqlalchemy import URL
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

DATABASE_DIR = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 56543
APP_USER = "tradebot"
ADMIN_USER = "tradebot_local_admin"
DATABASE = "tradebot"


class DatabaseMissing(ValueError):
    """В локальном кластере ещё нет запрошенной базы."""


class PostgresBinariesMissing(ValueError):
    """Для этого каталога данных не найдены серверные утилиты."""


@dataclass(frozen=True)
class LocalDatabase:
    home: Path
    name: str
    port: int = PORT
    password: str | None = None
    bin_dir: Path | None = None

    @property
    def data(self) -> Path:
        return self.home / "pgdata"

    @property
    def major(self) -> str | None:
        version_file = self.data / "PG_VERSION"
        return (
            version_file.read_text(encoding="ascii").strip()
            if version_file.is_file()
            else None
        )


def database_name(value: str) -> str:
    if not re.fullmatch("[a-z][a-z0-9_]{0,62}", value) or value in {
        "postgres",
        "template0",
        "template1",
    }:
        raise argparse.ArgumentTypeError(
            "Укажи имя базы проекта, например tradebot_copy."
        )
    return value


def add_database_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--database", type=database_name, default=DATABASE, help="Имя локальной базы"
    )


def configured_url(settings: dict) -> URL | None:
    value = getenv("TRADEBOT_DATABASE_URL") or settings.get("TRADEBOT_DATABASE_URL")
    if not value:
        return None
    url = make_url(value)
    if url.get_backend_name() != "postgresql":
        raise ValueError("TRADEBOT_DATABASE_URL должен указывать на PostgreSQL.")
    return url


def uses_local_postgres(url: URL, port: int) -> bool:
    return not url.query and (url.username, url.host, url.port) == (
        APP_USER,
        HOST,
        port,
    )


def local_settings(database: str, settings: dict | None = None) -> LocalDatabase:
    if settings is None:
        settings = dotenv_values(DATABASE_DIR / ".env")
    port = int(
        getenv("TRADEBOT_LOCAL_POSTGRES_PORT")
        or settings.get("TRADEBOT_LOCAL_POSTGRES_PORT")
        or PORT
    )
    if not 1 <= port <= 65535:
        raise ValueError(
            "TRADEBOT_LOCAL_POSTGRES_PORT должен быть в диапазоне от 1 до 65535."
        )
    directory = getenv("TRADEBOT_POSTGRES_BIN") or settings.get("TRADEBOT_POSTGRES_BIN")
    url = configured_url(settings)
    password = url.password if url and uses_local_postgres(url, port) else None
    return LocalDatabase(
        DATABASE_DIR / ".local",
        database,
        port,
        password,
        Path(directory).expanduser().resolve() if directory else None,
    )


def executable(bin_dir: Path, name: str) -> Path:
    return bin_dir / (name + (".exe" if sys.platform == "win32" else ""))


def find_postgres_bin(config: LocalDatabase) -> Path:
    major = config.major
    locator = config.home / "postgres-bin"
    if config.bin_dir is not None:
        candidates = [config.bin_dir]
    else:
        candidates = (
            [Path(locator.read_text(encoding="utf-8").strip())]
            if locator.is_file()
            else []
        )
        candidates.append(config.home / "pgsql" / "bin")
        if binary := shutil.which("pg_ctl"):
            candidates.append(Path(binary).parent)
        if major and sys.platform.startswith("linux"):
            candidates.append(Path("/usr/lib/postgresql") / major / "bin")
        if pg_config := shutil.which("pg_config"):
            try:
                result = subprocess.run(
                    [pg_config, "--bindir"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            else:
                if result.returncode == 0 and result.stdout.strip():
                    candidates.append(Path(result.stdout.strip()))

    for candidate in candidates:
        if not all(
            executable(candidate, name).is_file()
            for name in ("pg_ctl", "initdb", "postgres")
        ):
            continue
        try:
            result = subprocess.run(
                [str(executable(candidate, "pg_ctl")), "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        match = re.search(r"PostgreSQL\)\s+(\d+)", result.stdout)
        if result.returncode == 0 and match and (major is None or match[1] == major):
            return candidate.resolve()
    version = f" версии {major}" if major else ""
    raise PostgresBinariesMissing(
        f"Не найдены утилиты PostgreSQL{version}. Укажи папку bin в TRADEBOT_POSTGRES_BIN."
    )


def cluster_command(binary: Path, *args: str, timeout: int = 60) -> int:
    try:
        return subprocess.run(
            [str(binary), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            timeout=timeout,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        raise ValueError(f"{binary.name} не завершился за {timeout} секунд.") from None


def start_cluster(config: LocalDatabase, bin_dir: Path) -> None:
    pg_ctl = executable(bin_dir, "pg_ctl")
    state = cluster_command(pg_ctl, "status", "-D", str(config.data))
    if state == 3:
        options = f"-h {HOST} -p {config.port}"
        if sys.platform != "win32":
            # Клиенты проекта используют TCP. Системный каталог сокетов может быть занят или недоступен.
            options += " -c unix_socket_directories="
        log = config.home / "postgres.log"
        result = cluster_command(
            pg_ctl,
            "start",
            "-D",
            str(config.data),
            "-l",
            str(log),
            "-o",
            options,
            "-w",
        )
        if result:
            raise ValueError(f"PostgreSQL не запустился. Проверь {log}.")
    elif state:
        raise ValueError(
            f"Не удалось определить состояние PostgreSQL ({state}). Проверь {config.data}."
        )
    # Проверяем порт именно этого кластера, прежде чем подключаться.
    status = (config.data / "postmaster.pid").read_text(encoding="utf-8").splitlines()
    if len(status) < 4 or status[3] != str(config.port):
        raise ValueError(
            f"Этот сервер запущен на другом порту. Проверь TRADEBOT_LOCAL_POSTGRES_PORT и {config.data}."
        )


def connect(port: int, user: str, password: str, database: str):
    return psycopg.connect(
        host=HOST,
        port=port,
        user=user,
        password=password,
        dbname=database,
        connect_timeout=5,
        autocommit=True,
    )


def read_password(path: Path) -> str:
    return path.read_text(encoding="utf-8").rstrip("\r\n")


def database_url(config: LocalDatabase, password: str) -> URL:
    return URL.create(
        "postgresql+psycopg", APP_USER, password, HOST, config.port, config.name
    )


def start_local_database(config: LocalDatabase) -> URL:
    """Запустить кластер и проверить наличие базы и доступ к ней."""
    if not config.home.is_dir():
        raise DatabaseMissing(f"Локальная база {config.name} ещё не создана.")
    try:
        with FileLock(config.home / "postgres.lock", timeout=180):
            if config.major is None:
                if config.data.exists() and any(config.data.iterdir()):
                    raise ValueError(
                        f"Найден непустой каталог без PG_VERSION. Проверь {config.data}."
                    )
                raise DatabaseMissing(f"Локальная база {config.name} ещё не создана.")
            start_cluster(config, find_postgres_bin(config))
            app_file = config.home / "postgres-app-password"
            if config.password is None and not app_file.is_file():
                raise ValueError(
                    "Проверь postgres-app-password в .local или адрес подключения в .env."
                )
            password = (
                config.password
                if config.password is not None
                else read_password(app_file)
            )
            try:
                with connect(config.port, APP_USER, password, config.name):
                    return database_url(config, password)
            except psycopg.OperationalError:
                # Ошибка входа сама по себе ничего не говорит о наличии базы.
                admin_file = config.home / "postgres-admin-password"
                if admin_file.is_file():
                    try:
                        with connect(
                            config.port,
                            ADMIN_USER,
                            read_password(admin_file),
                            "postgres",
                        ) as admin:
                            exists = admin.execute(
                                "SELECT 1 FROM pg_database WHERE datname = %s",
                                (config.name,),
                            ).fetchone()
                    except psycopg.Error:
                        pass
                    else:
                        if exists is None:
                            raise DatabaseMissing(
                                f"Локальная база {config.name} ещё не создана."
                            ) from None
                raise ValueError(
                    f"Не удалось подключиться к {config.name}. Проверь пароль и настройки PostgreSQL."
                ) from None
    except Timeout:
        raise ValueError("Другой запуск ещё подготавливает PostgreSQL.") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_database_argument(parser)
    args = parser.parse_args()
    try:
        config = local_settings(args.database)
        try:
            url = start_local_database(config)
        except DatabaseMissing as error:
            print(error)
            try:
                answer = input("Создать базу? [д/Н] ").strip().casefold()
            except EOFError:
                answer = ""
            if answer not in {"д", "да", "y", "yes"}:
                print("Создание базы отменено.")
                return 0
            from Database.create_db import create_local_database

            url = create_local_database(config)
    except SQLAlchemyError:
        print("Проверь TRADEBOT_DATABASE_URL в backend/Database/.env.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(
        f"База {url.database} запущена на {url.host}:{url.port}. Каталог данных: {config.data}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
