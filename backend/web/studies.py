"""Локальный журнал исследований. Путь к файлу никогда не приходит из браузера."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2] / "docs" / "experiments"
RECORD = re.compile(r"([0-9]{3,})-[\w-]+\.md")
KEY = re.compile(r"(?:train|forecast|simulation):[a-f0-9]{32}|forecast:[a-f0-9]{64}")
MAX_BYTES = 512 * 1024

def _header(text):
    """Простые поля и списки. Сохраняем ведущие нули ID и запрещаем ссылки YAML."""
    if not text.startswith("---\n"):
        return {}, text
    end = re.search(r"^---[ \t]*$", text[4:], re.MULTILINE)
    if not end or end.start() > 16384:
        raise ValueError
    raw = text[4 : 4 + end.start()]
    for event in yaml.parse(raw, Loader=yaml.BaseLoader):
        if getattr(event, "anchor", None) or getattr(event, "tag", None):
            raise ValueError
    node = yaml.compose(raw, Loader=yaml.BaseLoader)
    if not isinstance(node, yaml.MappingNode):
        raise ValueError
    fields = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.value in fields:
            raise ValueError
        if isinstance(value, yaml.ScalarNode):
            fields[key.value] = value.value.strip()
        elif isinstance(value, yaml.SequenceNode) and all(
            isinstance(v, yaml.ScalarNode) for v in value.value
        ):
            fields[key.value] = [v.value.strip() for v in value.value]
        else:
            raise ValueError
    return fields, text[4 + end.end() :].lstrip()


def _record(path, number, text):
    meta, body = _header(text)
    if not body.strip() or meta.get("id", number) != number:
        raise ValueError
    title = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    result = {
        "id": number,
        "text": body,
        "title": re.sub(rf"^{number}\s*[·.]*\s*", "", title[1]) if title else path.stem,
        "type": "archive",
        "direction": "",
        "status": "",
        "period": "",
        "timeframe": "",
        "period_previously_used": "",
        "question": "",
        "hypothesis_status": "",
        "hypothesis": "",
        "conclusion": "",
    }
    for name in set(result) - {"id", "text"}:
        if name in meta:
            if not isinstance(meta[name], str):
                raise ValueError
            result[name] = meta[name]
    for name in (
        "tags",
        "models",
        "symbols",
        "runs",
        "related_experiments",
        "journal",
        "hypotheses",
        "observations",
        "criteria",
        "findings",
    ):
        values = meta.get(name, [])
        if not isinstance(values, list):
            raise ValueError
        # Выводы сопоставляются с критериями по позиции. Две одинаковые
        # оценки допустимы, их удаление сдвинуло бы все следующие выводы.
        result[name] = values if name in ("criteria", "findings") else list(dict.fromkeys(values))
    if any(not KEY.fullmatch(key) for key in result["runs"]):
        raise ValueError
    if any(not re.fullmatch(r"[0-9]{3,}", x) for x in result["related_experiments"]):
        raise ValueError

    return result


def listing():
    """Изолировать проблемы одной записи, не открывать архивы и внешние ссылки."""
    warnings = []
    records = {}
    if any(p.is_symlink() or p.is_junction() for p in (ROOT, ROOT.parent)):
        return {"items": [], "warnings": ["Проверьте путь к журналу исследований."]}
    try:
        files = sorted(ROOT.iterdir())
    except OSError:
        return {"items": [], "warnings": ["Каталог исследований недоступен."]}
    for path in files:
        match = RECORD.fullmatch(path.name)
        if not match:
            continue
        number = match[1]
        if number in records:
            records[number] = None
            warnings.append(f"Несколько записей с номером {number}. Уточните номера.")
            continue
        records[number] = None
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES or b"\0" in raw:
                raise ValueError
            text = raw.decode("utf-8-sig").replace("\r\n", "\n")
            records[number] = _record(path, number, text)
        except (ValueError, RecursionError, OSError, yaml.YAMLError):
            warnings.append(
                f"Запись {number} недоступна. Проверьте файл и шапку Markdown."
            )
    items = [records[n] for n in sorted(records, key=int, reverse=True) if records[n]]
    return {"items": items, "warnings": warnings}
