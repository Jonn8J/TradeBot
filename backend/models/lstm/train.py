"""Обучение LSTM на общей последовательности признаков M15."""

from functools import partial

from torch import nn

from models.torch_forecast import fit_regressor, resolve_optimizer
from models.torch_forecast import versions as versions


class LSTMRegressor(nn.Module):
    """LSTM обрабатывает свечи по порядку и отдаёт последнее состояние."""

    def __init__(self, feature_count, hidden_size, *, layers=1, dropout=0.0, outputs=1):
        super().__init__()
        self.lstm = nn.LSTM(
            feature_count, hidden_size, num_layers=layers, batch_first=True
        )
        # Dropout перед выходным слоем действует и у однослойной LSTM.
        self.dropout = nn.Dropout(dropout)
        self.output = nn.Linear(hidden_size, outputs)

    def forward(self, sequence):
        states, _ = self.lstm(sequence)
        return self.output(self.dropout(states[:, -1])).squeeze(-1)


def resolve_config(params):
    # Для старых конфигов подставляем число слоёв и dropout.
    return resolve_optimizer({"layers": 1, "dropout": 0.0, **params})


def build_model(feature_count, params, *, outputs=1):
    return LSTMRegressor(
        feature_count,
        params["hidden_size"],
        layers=params.get("layers", 1),
        dropout=params.get("dropout", 0.0),
        outputs=outputs,
    )


# Общий цикл обучения получает архитектуру и настройки этой модели.
fit = partial(fit_regressor, build_model, resolve_config)
