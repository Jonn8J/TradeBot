"""Обучение LightGBM на общей последовательности признаков M15."""

from importlib.metadata import version
from pathlib import Path

from lightgbm import Dataset, early_stopping, train


def fit(x_train, y_train, x_valid, y_valid, params, *, weights=None):
    """Обучить регрессию по абсолютной ошибке в базисных пунктах."""
    return fit_booster(x_train, y_train, x_valid, y_valid, params, weights=weights)


def fit_classifier(x_train, y_train, x_valid, y_valid, params, *, weights):
    """Обучить LightGBM предсказывать вероятности трёх исходов."""
    return fit_booster(
        x_train,
        y_train,
        x_valid,
        y_valid,
        params,
        weights=weights,
        objective={
            "objective": "multiclass",
            "metric": "multi_logloss",
            "num_class": 3,
        },
    )


def fit_booster(x_train, y_train, x_valid, y_valid, params, *, weights, objective=None):
    # Разворачиваем каждое окно 8 × 5 в одну строку из 40 столбцов.
    train_matrix = x_train.reshape(len(x_train), -1)
    valid_matrix = x_valid.reshape(len(x_valid), -1)
    training = Dataset(train_matrix, label=y_train)
    # Параметр reference использует для валидации разбиения значений из обучения.
    validation = Dataset(valid_matrix, label=y_valid, reference=training)
    booster = train(
        {
            **(objective or {"objective": "regression_l1", "metric": "l1"}),
            "learning_rate": params["learning_rate"],
            "num_leaves": params["num_leaves"],
            "min_data_in_leaf": params["min_data_in_leaf"],
            "seed": params["seed"],
            "num_threads": params["threads"],
            "deterministic": True,
            "force_col_wise": True,
            "verbosity": -1,
        },
        training,
        num_boost_round=params["rounds"],
        valid_sets=[validation],
        callbacks=[early_stopping(params["patience"], verbose=False)],
    )
    # Сохраняем деревья до лучшей итерации по валидационной ошибке.
    if weights is not None:
        # На Windows нативный файловый API LightGBM не всегда понимает кириллицу.
        model = booster.model_to_string(num_iteration=booster.best_iteration)
        Path(weights).write_bytes(model.encode("utf-8"))
    return booster.predict(valid_matrix), {"best_iteration": booster.best_iteration}


def versions(params=None):
    return {"lightgbm": version("lightgbm")}
