from functools import partial

from models.lstm.train import build_model
from models.torch_forecast import strategy_signals

signals = partial(strategy_signals, build_model)
