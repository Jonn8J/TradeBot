"""Обучение и загрузка моделей PyTorch для закрытых M15."""

from importlib.metadata import version

import numpy as np
import torch
from torch import nn

from models.hourly_forecast import FEATURE_NAMES, forecast_signals
from tradebot.candles import M5


def resolve_optimizer(params):
    """Дополнить JSON значениями оптимизатора перед обучением и сохранением."""
    supplied = params.get("optimizer", {})
    if not isinstance(supplied, dict):
        raise ValueError("optimizer должен быть объектом с полем name.")
    name = str(supplied.get("name", "adamw")).lower()
    if name not in ("adam", "adamw", "lion"):
        raise ValueError("Допустимые оптимизаторы: adam, adamw, lion.")
    options = dict(supplied)
    options["name"] = name
    options.setdefault("betas", [0.9, 0.99 if name == "lion" else 0.999])
    options.setdefault("weight_decay", 0.01 if name == "adamw" else 0.0)
    if name != "lion":
        options.setdefault("eps", 1e-8)
    allowed = (
        {"name", "betas", "weight_decay", "eps"}
        if name != "lion"
        else {"name", "betas", "weight_decay"}
    )
    unknown = options.keys() - allowed
    if unknown:
        raise ValueError(
            f"Оптимизатор {name} не поддерживает поля: {', '.join(sorted(unknown))}."
        )
    return {**params, "optimizer": options}


def make_optimizer(model, params):
    """Создать оптимизатор, который обновляет веса модели на каждом пакете."""
    settings = params["optimizer"].copy()
    name = settings.pop("name")
    settings["betas"] = tuple(settings["betas"])
    if name == "lion":
        from lion_pytorch import Lion

        return Lion(model.parameters(), lr=params["learning_rate"], **settings)
    optimizer = torch.optim.Adam if name == "adam" else torch.optim.AdamW
    return optimizer(model.parameters(), lr=params["learning_rate"], **settings)


def fit_regressor(
    build_model,
    resolve_config,
    x_train,
    y_train,
    x_valid,
    y_valid,
    params,
    *,
    weights=None,
    squared_error=False,
):
    return fit_network(
        build_model,
        resolve_config,
        x_train,
        y_train,
        x_valid,
        y_valid,
        params,
        weights=weights,
        squared_error=squared_error,
    )


def fit_classifier(
    build_model, resolve_config, x_train, y_train, x_valid, y_valid, params, *, weights
):
    """Обучить три исхода с кросс-энтропией и выбрать эпоху на валидации."""
    return fit_network(
        build_model,
        resolve_config,
        x_train,
        y_train,
        x_valid,
        y_valid,
        params,
        weights=weights,
        classification=True,
    )


def fit_network(
    build_model,
    resolve_config,
    x_train,
    y_train,
    x_valid,
    y_valid,
    params,
    *,
    weights,
    classification=False,
    squared_error=False,
):
    """Обучить нейросеть и выбрать эпоху с минимальной ошибкой на валидации."""
    params = resolve_config(params)
    torch.manual_seed(params["seed"])
    torch.set_num_threads(params["threads"])
    # По осям «примеры» и «свечи» получаем среднее и масштаб для каждого признака.
    # Для валидации используем те же значения, полученные на обучающих данных.
    center = x_train.mean(axis=(0, 1))
    scale = x_train.std(axis=(0, 1))
    scale[scale == 0] = 1
    train_features = torch.from_numpy((x_train - center) / scale)
    valid_features = torch.from_numpy((x_valid - center) / scale)
    if classification:
        train_target = torch.from_numpy(y_train)
        model = build_model(x_train.shape[-1], params, outputs=3)
        loss = nn.CrossEntropyLoss()
    else:
        # В регрессии сеть учится на процентах, а отчёт возвращает базисные пункты.
        train_target = torch.from_numpy(y_train / 100)
        model = build_model(x_train.shape[-1], params)
        loss = nn.MSELoss() if squared_error else nn.L1Loss()
    optimizer = make_optimizer(model, params)
    best_error = float("inf")
    best_predictions = None
    best_epoch = 0
    best_weights = None
    # Эпоха означает один проход по обучающей выборке пакетами batch_size.
    for epoch in range(1, params["epochs"] + 1):
        model.train()
        for batch in torch.randperm(len(train_features)).split(params["batch_size"]):
            optimizer.zero_grad()
            loss(model(train_features[batch]), train_target[batch]).backward()
            optimizer.step()

        # На валидации отключаем dropout и расчёт градиентов.
        model.eval()
        with torch.no_grad():
            output = model(valid_features)
            if classification:
                prediction = output.softmax(dim=-1).numpy()
                error = loss(output, torch.from_numpy(y_valid)).item()
            else:
                prediction = output.numpy() * 100
                residuals = y_valid - prediction
                error = float(np.mean(residuals ** 2 if squared_error else np.abs(residuals)))
        if error < best_error:
            best_error, best_predictions, best_epoch = error, prediction, epoch
            if weights is not None:
                # Сохраняем состояние выбранной эпохи до следующего шага обучения.
                best_weights = {
                    key: value.detach().clone()
                    for key, value in model.state_dict().items()
                }
        # Прекращаем обучение, когда валидационная ошибка долго не улучшается.
        if epoch - best_epoch >= params["patience"]:
            break
    if best_predictions is None:
        raise ValueError("Обучение не дало конечной ошибки.")
    if weights is not None:
        torch.save(best_weights, weights)
    return best_predictions, {
        "best_epoch": best_epoch,
        "train_feature_mean": center.tolist(),
        "train_feature_std": scale.tolist(),
    }


def versions(params=None):
    packages = {"torch": version("torch")}
    if params and params.get("optimizer", {}).get("name") == "lion":
        packages["lion-pytorch"] = version("lion-pytorch")
    return packages


def load_predictor(
    build_model,
    params,
    artifact,
    *,
    feature_count=len(FEATURE_NAMES),
    classification=False,
):
    """Восстановить веса и масштабирование конкретной версии модели."""
    torch.set_num_threads(params["threads"])
    model = (
        build_model(feature_count, params, outputs=3)
        if classification
        else build_model(feature_count, params)
    )
    model.load_state_dict(
        torch.load(
            artifact.directory / artifact.model.weights,
            map_location="cpu",
            weights_only=True,
        )
    )
    model.eval()
    training = artifact.metadata["training"]
    center = np.asarray(training["train_feature_mean"], dtype=np.float32)
    scale = np.asarray(training["train_feature_std"], dtype=np.float32)

    def predict(features):
        inputs = torch.from_numpy((features - center) / scale)
        with torch.no_grad():
            outputs = [
                model(batch) for batch in inputs.split(params.get("batch_size", 256))
            ]
            if classification:
                return np.concatenate(
                    [output.softmax(dim=-1).numpy() for output in outputs]
                )
            return np.concatenate([output.numpy() for output in outputs]) * 100

    return predict


def strategy_signals(build_model, bars, params, artifact, *, interval=M5):
    return forecast_signals(
        bars,
        load_predictor(build_model, params, artifact),
        lookback=artifact.metadata["lookback"],
        horizon_minutes=artifact.metadata["horizon_minutes"],
        interval=interval,
    )
