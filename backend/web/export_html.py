"""Автономный просмотр одного проверенного сравнения без HTTP и сторонних библиотек."""

import argparse
import json
from pathlib import Path

from results.packages import read_comparison
from web.comparison import WEB


def export_html(folder: Path, destination: Path):
    # Код и стили берём только из текущего проекта. Данные не могут закрыть тег script.
    data = read_comparison(folder)
    body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    body = body.replace("<", r"\u003c")
    html = (WEB / "index.html").read_text(encoding="utf-8")
    style = (WEB / "comparison.css").read_text(encoding="utf-8")
    script = (WEB / "comparison.js").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="/comparison.css">', f"<style>{style}</style>")
    html = html.replace('<script defer src="/comparison.js"></script>', "")
    html = html.replace("</body>", f'<script type="application/json" id="snapshot">{body}</script>'
                        f"<script>{script}</script></body>")
    with destination.open("x", encoding="utf-8") as file:
        file.write(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export_html(args.folder, args.destination)
