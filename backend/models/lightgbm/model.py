"""Две задачи M15. Сохраняем также деревья после лучшей итерации."""

import math

import lightgbm as lgb


def validate(params):
    for key in (
        "seed",
        "threads",
        "num_leaves",
        "min_data_in_leaf",
        "rounds",
        "patience",
    ):
        if type(params[key]) is not int or params[key] < (0 if key == "seed" else 1):
            raise ValueError(f"Недопустимый параметр LightGBM {key}")
    rate = params["learning_rate"]
    if (
        type(rate) not in (int, float)
        or not math.isfinite(rate)
        or rate <= 0
        or params["num_leaves"] < 2
    ):
        raise ValueError("Проверьте learning_rate и num_leaves")


def fit(
    x_train, y_train, x_valid, y_valid, params, *, name, folder, signature, resume=False
):
    if resume:
        raise ValueError("Возобновление предусмотрено для PyTorch.")
    objective, metric = (
        ("binary", "binary_logloss") if name == "p_buy" else ("regression", "l2")
    )
    train = lgb.Dataset(x_train.reshape(len(x_train), -1), label=y_train)
    valid = lgb.Dataset(
        x_valid.reshape(len(x_valid), -1), label=y_valid, reference=train
    )
    scores = {}
    model = lgb.train(
        dict(
            objective=objective,
            metric=metric,
            learning_rate=params["learning_rate"],
            num_leaves=params["num_leaves"],
            min_data_in_leaf=params["min_data_in_leaf"],
            seed=params["seed"],
            num_threads=params["threads"],
            deterministic=True,
            force_col_wise=True,
            verbosity=-1,
        ),
        train,
        num_boost_round=params["rounds"],
        valid_sets=[train, valid],
        valid_names=["train", "validation"],
        keep_training_booster=True,
        callbacks=[
            lgb.record_evaluation(scores),
            lgb.early_stopping(params["patience"], verbose=False),
        ],
    )
    for file, n in [("best.txt", model.best_iteration), ("last.txt", -1)]:
        (folder / file).write_bytes(model.model_to_string(num_iteration=n).encode())
    history = [
        dict(train=a, validation=b)
        for a, b in zip(
            scores["train"][metric], scores["validation"][metric], strict=True
        )
    ]
    return dict(
        best_iteration=model.best_iteration,
        history=history,
        last_iteration=model.current_iteration(),
    )


def predict(x, params, *, name, folder):
    model = lgb.Booster(model_str=(folder / "best.txt").read_text(encoding="utf-8"))
    return model.predict(x.reshape(len(x), -1), num_threads=params["threads"])
