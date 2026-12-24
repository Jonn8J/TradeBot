"""Выбор локального каталога без импорта симулятора или моделей."""

import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]


def data_root() -> Path:
    """Общий каталог B01–B04. Относительные настройки считаем от корня проекта."""
    setting = PROJECT / ".local" / "data-root.txt"
    value = os.environ.get("TRADEBOT_DATA", "").strip()
    if not value and setting.is_file():
        value = setting.read_text(encoding="utf-8-sig").strip()
        if not value:
            raise ValueError(f"Укажите каталог данных в {setting} или удалите пустой файл.")
    if value:
        return (PROJECT / Path(value).expanduser()).resolve()

    # Не переключаем уже начатое исследование при изменении прав на папку.
    local = PROJECT / ".local" / "TradeBotData"
    shared = PROJECT.parent / "TradeBotData"
    if local.is_dir() or shared == PROJECT:
        return local
    try:
        shared.mkdir(exist_ok=True)
    except PermissionError:
        if shared.exists():
            raise
        local.mkdir(parents=True, exist_ok=True)
        return local
    return shared
