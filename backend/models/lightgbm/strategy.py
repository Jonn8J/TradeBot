from lightgbm import Booster

from models.hourly_forecast import forecast_signals
from tradebot.candles import M5


def load_predictor(artifact):
    booster = Booster(model_file=str(artifact.directory / artifact.model.weights))

    def predict(features):
        return booster.predict(features.reshape(len(features), -1))

    return predict


def signals(bars, params, artifact, *, interval=M5):
    return forecast_signals(
        bars,
        load_predictor(artifact),
        lookback=artifact.metadata["lookback"],
        horizon_minutes=artifact.metadata["horizon_minutes"],
        interval=interval,
    )
