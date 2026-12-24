"""Обучение одной задачи на CPU. Входы уже преобразованы модулем datasets."""

import hashlib
import math
import pickle
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile

import numpy as np
import torch
from torch import nn

from models.lstm.model import build_model, validate_architecture
from models.torch_forecast import make_optimizer, resolve_optimizer, versions


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate(params):
    positive = {"threads", "epochs", "patience", "batch_size"}
    expected = positive | {
        "seed",
        "learning_rate",
        "optimizer",
        "layers",
        "hidden_size",
        "dropout",
    }
    if not isinstance(params, dict) or set(params) != expected:
        raise ValueError("Набор параметров LSTM не соответствует defaults.yaml.")
    validate_architecture(params)
    for key in positive:
        if type(params[key]) is not int or params[key] < 1:
            raise ValueError(f"{key} должен быть положительным целым.")
    if type(params["seed"]) is not int or not 0 <= params["seed"] < 2**63:
        raise ValueError("Нужен целый seed от 0 до 2⁶³−1.")
    if not _number(params["learning_rate"]) or params["learning_rate"] <= 0:
        raise ValueError("learning_rate должен быть положительным.")
    options = resolve_optimizer(params)["optimizer"]
    betas = options["betas"]
    if (
        not isinstance(betas, (list, tuple))
        or len(betas) != 2
        or not all(_number(v) and 0 <= v < 1 for v in betas)
        or not _number(options["weight_decay"])
        or options["weight_decay"] < 0
        or not _number(options.get("eps", 1))
        or options.get("eps", 1) <= 0
    ):
        raise ValueError("Проверьте betas, weight_decay и eps оптимизатора.")


def _objective(name):
    if name == "p_buy":
        return nn.BCEWithLogitsLoss()
    if name == "next_bps":
        return nn.MSELoss()
    raise ValueError(f"Неизвестная задача PyTorch: {name}")


@contextmanager
def _cpu(params):
    # Не менять последовательность случайных чисел и число потоков у вызывающего.
    previous_threads = torch.get_num_threads()
    with torch.random.fork_rng(devices=[]):
        try:
            torch.set_num_threads(params["threads"])
            torch.default_generator.manual_seed(params["seed"])
            yield
        finally:
            torch.set_num_threads(previous_threads)


def _save(value, path):
    # Пишем на том же диске. При сбое до replace остаётся предыдущая полная эпоха.
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            torch.save(value, stream)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _load(path):
    try:
        # У незавершённого запуска пока нет паспорта с хешами файлов.
        with ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise BadZipFile
        return torch.load(path, map_location="cpu", weights_only=True)
    except (BadZipFile, RuntimeError, EOFError, pickle.UnpicklingError) as exc:
        raise ValueError(f"Повреждён файл {path.name}.") from exc


def _features(x):
    if x.ndim != 3 or min(x.shape) < 1 or not np.isfinite(x).all():
        raise ValueError("Ожидается конечная матрица [примеры, свечи, признаки].")
    return torch.as_tensor(x, dtype=torch.float32)


def _examples(x, y, name):
    inputs = _features(x)
    if y.shape != (len(x),) or not np.isfinite(y).all():
        raise ValueError("Для каждого обучающего окна нужна созревшая метка.")
    if name == "p_buy" and not np.isin(y, [0, 1]).all():
        raise ValueError("Метки p_buy должны быть бинарными.")
    return inputs, torch.as_tensor(y, dtype=torch.float32)


def _digest(tensor):
    array = tensor.contiguous().numpy()
    return (list(array.shape), hashlib.sha256(array).hexdigest())


def _checkpoint(path, identity):
    saved = _load(path)
    if not isinstance(saved, dict) or saved.get("identity") != identity:
        raise ValueError(
            "Контрольная точка несовместима с данными, задачей или настройками."
        )
    required = {"model", "optimizer", "rng", "shuffle", "best"}
    history = saved.get("history")
    if (
        not required.issubset(saved)
        or not isinstance(history, list)
        or not history
        or len(history) > identity["params"]["epochs"]
        or saved.get("epoch") != len(history)
        or not all(
            isinstance(row, dict)
            and _number(row.get("train"))
            and _number(row.get("validation"))
            for row in history
        )
        or saved.get("best_epoch") != 1 + np.argmin([r["validation"] for r in history])
    ):
        raise ValueError("Неполная контрольная точка или повреждена история обучения.")
    return saved


def fit(
    x_train, y_train, x_valid, y_valid, params, *, name, folder, signature, resume=False
):
    validate(params)
    return fit_network(
        build_model,
        x_train,
        y_train,
        x_valid,
        y_valid,
        params,
        name=name,
        folder=folder,
        signature=signature,
        resume=resume,
    )


def fit_network(
    build,
    x_train,
    y_train,
    x_valid,
    y_valid,
    params,
    *,
    name,
    folder,
    signature,
    resume=False,
):
    """Общий цикл сетей с одним выходом. Архитектуру проверяет вызывающий."""
    objective = _objective(name)
    train_x, train_y = _examples(x_train, y_train, name)
    valid_x, valid_y = _examples(x_valid, y_valid, name)
    if train_x.shape[1:] != valid_x.shape[1:]:
        raise ValueError("Разные размеры окон обучения и валидации.")
    params = resolve_optimizer(params)
    identity = {
        "version": 1,
        "network": f"{build.__module__}.{build.__qualname__}",
        "signature": signature,
        "task": name,
        "params": params,
        "versions": versions(params),
        "data": [_digest(t) for t in (train_x, train_y, valid_x, valid_y)],
    }
    last_path = folder / "last.ckpt"
    best_path = folder / "best.pt"
    if not resume and (last_path.exists() or best_path.exists()):
        raise ValueError("Для нового обучения нужен новый каталог.")
    if resume and best_path.exists() and not last_path.exists():
        raise ValueError("Для возобновления нужен last.ckpt.")
    with _cpu(params):
        model = build(train_x.shape[-1], params)
        optimizer = make_optimizer(model, params)
        shuffle = torch.Generator().manual_seed(params["seed"])
        history = []
        best_epoch = 0
        best_loss = math.inf
        if resume and last_path.exists():
            saved = _checkpoint(last_path, identity)
            model.load_state_dict(saved["model"])
            optimizer.load_state_dict(saved["optimizer"])
            history = saved["history"]
            best_epoch = saved["best_epoch"]
            best_loss = history[best_epoch - 1]["validation"]
            best_weights = saved["best"]
            torch.set_rng_state(saved["rng"])
            shuffle.set_state(saved["shuffle"])

        # Остановка проверяется и перед первой эпохой после восстановления.
        while (
            len(history) < params["epochs"]
            and len(history) - best_epoch < params["patience"]
        ):
            model.train()
            total = 0.0
            batches = torch.randperm(len(train_x), generator=shuffle).split(
                params["batch_size"]
            )
            for batch in batches:
                optimizer.zero_grad(set_to_none=True)
                loss = objective(model(train_x[batch]), train_y[batch])
                if not torch.isfinite(loss):
                    raise ValueError("Нечисловая ошибка на обучении.")
                total += loss.item() * len(batch)
                loss.backward()
                optimizer.step()

            model.eval()
            with torch.no_grad():
                error = objective(model(valid_x), valid_y).item()
            if not math.isfinite(error):
                raise ValueError("Нечисловая ошибка на валидации.")
            history.append({"train": total / len(train_x), "validation": error})
            if error < best_loss:
                best_loss = error
                best_epoch = len(history)
                best_weights = deepcopy(model.state_dict())
            # Один файл содержит оба состояния. best.pt можно восстановить даже
            # после сбоя между записью последней эпохи и публикацией лучших весов.
            _save(
                {
                    "identity": identity,
                    "epoch": len(history),
                    "model": model.state_dict(),
                    "optimizer": optimizer.state_dict(),
                    "rng": torch.get_rng_state(),
                    "shuffle": shuffle.get_state(),
                    "history": history,
                    "best": best_weights,
                    "best_epoch": best_epoch,
                },
                last_path,
            )
        _save(best_weights, best_path)
    return {"best_epoch": best_epoch, "last_epoch": len(history), "history": history}


def predict(x, params, *, name, folder):
    validate(params)
    return predict_network(build_model, x, params, name=name, folder=folder)


def predict_network(build, x, params, *, name, folder):
    _objective(name)
    inputs = _features(x)
    with _cpu(params), torch.inference_mode():
        model = build(inputs.shape[-1], params)
        model.load_state_dict(_load(folder / "best.pt"))
        model.eval()
        scores = torch.cat(
            [model(batch) for batch in inputs.split(params["batch_size"])]
        )
        if scores.shape != (len(x),) or not torch.isfinite(scores).all():
            raise ValueError("Некорректный выход модели.")
        return (scores.sigmoid() if name == "p_buy" else scores).numpy()
