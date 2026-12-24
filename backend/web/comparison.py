"""Локальный просмотр сравнений. Запрос по ID открывает только выбранную папку."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from results.packages import read_comparison

WEB = Path(__file__).resolve().parents[2] / "frontend/web/comparison"
ASSETS = {
    "/": ("research.html", "text/html"),
    "/viewer": ("index.html", "text/html"),
    "/comparison.js": ("comparison.js", "text/javascript"),
    "/comparison.css": ("comparison.css", "text/css"),
}
for asset in ("research", "studies", "data", "runs"):
    ASSETS[f"/{asset}.js"] = (f"{asset}.js", "text/javascript")
    if asset != "runs":
        ASSETS[f"/{asset}.css"] = (f"{asset}.css", "text/css")
FIELDS = ("id", "title", "symbol", "timeframe", "created_at")


class Catalog:
    """Назначение ID определяют манифесты. Не принимаем путь от браузера."""

    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        self.lock = Lock()
        self.refresh()

    def refresh(self):
        # Во время обновления другие запросы продолжают видеть прежний целый индекс.
        summaries, paths, duplicates = {}, {}, set()
        invalid = 0
        for folder in self.root.iterdir():
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            manifest = folder / "manifest.json"
            try:
                if folder.is_symlink() or folder.is_junction() or manifest.is_symlink():
                    continue
                if not manifest.is_file():
                    continue
                item = json.loads(manifest.read_text(encoding="utf-8-sig"))
                summary = {k: item[k] for k in FIELDS}
                if not all(isinstance(s, str) and s.strip() for s in summary.values()):
                    raise ValueError
            except (OSError, KeyError, TypeError, ValueError):
                invalid += 1
                continue
            key = summary["id"]
            if key in paths:
                duplicates.add(key)
            else:
                summaries[key], paths[key] = summary, folder

        for key in duplicates:
            del paths[key], summaries[key]
        listing = {
            "items": sorted(summaries.values(), key=lambda row: row["created_at"], reverse=True),
            "invalid": invalid,
            "conflicts": len(duplicates),
        }
        with self.lock:
            self.paths, self.listing = paths, listing

    def get(self, key: str):
        with self.lock:
            folder = self.paths[key]
        if folder.is_symlink() or folder.is_junction():
            raise ValueError("Каталог изменён")
        result = read_comparison(folder)
        if result.get("id") != key:
            raise ValueError("Изменился идентификатор сравнения")
        return result


class Handler(BaseHTTPRequestHandler):
    def send(self, body, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.send(body.encode(), "application/json", status)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # При быстром переключении браузер отменяет предыдущий запрос.
            return

    def route(self):
        if self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"):
            return self.json({"error": "Доступен только локальный адрес."}, 403)
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        catalog = self.server.catalog
        try:
            if url.path in ASSETS:
                name, mime = ASSETS[url.path]
                return self.send((WEB / name).read_bytes(), mime)
            if url.path == "/api/catalog":
                if query.get("refresh") == ["1"]:
                    catalog.refresh()
                return self.json(catalog.listing)
            if url.path == "/api/comparison":
                return self.json(catalog.get(query.get("id", [""])[0]))
            if url.path == "/api/runs":
                catalog.refresh()
                return self.json(self.server.research.listing())
            if url.path in ("/api/run", "/api/run-data"):
                key = query.get("key", [""])[0]
                research = self.server.research
                return self.json(research.detail(key) if url.path == "/api/run" else research.data(key))
            if url.path == "/api/studies":
                if self.server.storage is None:
                    return self.json({"items": [], "warnings": ["Открыт отдельный каталог пакетов."]})
                from web import studies

                return self.json(studies.listing())
            if url.path == "/api/preparations":
                from web import market_data

                store = self.server.storage
                return self.json(market_data.preparations(store / "preparations" if store else None))
            if url.path == "/api/market" and self.server.storage is not None:
                from web import market_data

                fields = ("symbol", "start", "end", "source", "timeframe")
                try:
                    return self.json(market_data.market(**{k: query[k][0] for k in fields if k in query}))
                except Exception:
                    return self.json({"error": "Проверьте доступность базы и границы периода."}, 422)
        except KeyError:
            return self.json({"error": "Запись не найдена. Обновите каталог."}, 404)
        except (OSError, ValueError, TypeError):
            return self.json({"error": "Проверьте целостность пакета и обновите список."}, 422)
        self.json({"error": "Сравнение не найдено. Обновите список."}, 404)


class ComparisonServer(ThreadingHTTPServer):
    request_queue_size = 64
    # На Windows SO_REUSEADDR разрешает второму серверу перехватить тот же порт.
    allow_reuse_address = os.name != "nt"


def make_server(root: Path, port=8766, *, storage=None):
    from web.research_catalog import ResearchCatalog

    catalog = Catalog(root)
    research = ResearchCatalog(root, training=storage / "training" if storage else None)
    server = ComparisonServer(("127.0.0.1", port), Handler)
    server.catalog = catalog
    server.storage = storage
    server.research = research
    return server


def serve(root: Path, port=8766, *, storage=None):
    with make_server(root, port, storage=storage) as server:
        print(f"TradeBot — http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    # Run File и B04 должны выбирать один и тот же каталог и демонстрацию.
    from launchers.view import main

    main()
