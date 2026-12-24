"""Открыть стенд через Run File в редакторе или командой python start.py."""

if __name__ == "__main__":
    try:
        from launchers.view import main
    except ModuleNotFoundError as error:
        import sys

        raise SystemExit(
            f"В окружении {sys.executable} не найден модуль {error.name}. "
            "Выберите интерпретатор .venv и из корня проекта выполните "
            "python -m pip install -r requirements.txt"
        ) from error

    main()
