"""B04. Локальный просмотр готовых результатов без обучения и подключения к БД."""

import argparse
import errno
from pathlib import Path

from launchers.storage import data_root
from results.packages import import_package
from web.comparison import serve


def viewer_root(root: Path, project: Path) -> Path:
    """Учебный пример не должен попасть в каталог результатов исследований."""
    archive = project / "demo" / "example.zip"
    if archive.is_file() and not any(root.glob("*/manifest.json")):
        demo = project / ".local" / "demo"
        import_package(archive, demo)
        print(
            "Учебный пример. Для просмотра своих результатов выполните B03 "
            "и перезапустите B04."
        )
        return demo
    root.mkdir(exist_ok=True, parents=True)
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Номер порта должен быть от 0 до 65535.")
    storage = None if args.root else data_root()
    root = args.root or storage / "comparisons"
    if storage and any((storage / name).is_dir() for name in ("training", "preparations")):
        root.mkdir(exist_ok=True, parents=True)
    else:
        root = viewer_root(root, Path(__file__).resolve().parents[2])
        if storage and root != storage / "comparisons":
            storage = None
    try:
        serve(root, args.port, storage=storage)
    except OSError as exc:
        if exc.errno not in (errno.EADDRINUSE, 10048):
            raise
        raise SystemExit(
            f"Порт {args.port} занят. Если стенд уже запущен, откройте "
            f"http://127.0.0.1:{args.port}/. Для второго запуска выберите другой "
            "порт командой python -m launchers.view --port 8770."
        ) from None


if __name__ == "__main__":
    main()
