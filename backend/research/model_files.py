"""Каталог стратегий и сохранённых версий обучения."""

import json
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

MODELS = Path(__file__).resolve().parents[1] / "models"


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"В {path} ожидается объект JSON.")
    return data


@dataclass(frozen=True)
class Model:
    folder: Path
    title: str
    config: str
    weights: str | None

    @property
    def key(self) -> str:
        return self.folder.name

    def configs(self) -> list[Path]:
        default = self.folder / "configs" / self.config
        others = sorted(
            path for path in default.parent.parent.glob("*/*.json") if path != default
        )
        return [default, *others]

    def module(self, name: str):
        return import_module(f"models.{self.key}.{name}")


@dataclass(frozen=True)
class SavedModel:
    model: Model
    directory: Path
    metadata: dict


def discover_models() -> list[Model]:
    found = []
    for path in sorted(MODELS.glob("*/model.json")):
        manifest = read_json(path)
        if (
            not path.parent.name.isidentifier()
            or not (path.parent / "strategy.py").is_file()
        ):
            raise ValueError(f"Проверь папку модели {path.parent}.")
        found.append(
            Model(
                path.parent,
                manifest["title"],
                manifest["config"],
                manifest.get("weights"),
            )
        )
    return found


def default_config(model: str) -> dict:
    folder = MODELS / model
    manifest = read_json(folder / "model.json")
    return read_json(folder / "configs" / manifest["config"])


def saved_models(model: Model) -> list[SavedModel]:
    if model.weights is None:
        return []
    versions = []
    for path in sorted((model.folder / "artifacts").glob("*/metadata.json")):
        if (
            path.parent.name.startswith(".")
            or not (path.parent / model.weights).is_file()
        ):
            continue
        metadata = read_json(path)
        if metadata["model"] != model.key:
            raise ValueError(f"В {path} указан другой тип модели.")
        versions.append(SavedModel(model, path.parent, metadata))
    return sorted(
        versions, key=lambda version: version.metadata["created_at"], reverse=True
    )
