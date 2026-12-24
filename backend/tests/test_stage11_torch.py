"""Контроль одной эпохи, воспроизводимости перезапуска и единиц выхода LSTM."""

from pathlib import Path

import numpy as np
import pytest
import torch
import yaml

from models.lstm.model import build_model
from models.training import pytorch


@pytest.fixture
def params():
    path = Path(__file__).parents[1] / "models/lstm/defaults.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    pytorch.validate(cfg)
    return dict(cfg, hidden_size=6, epochs=5, batch_size=7, dropout=0.4, threads=1)


def examples(name):
    rng = np.random.default_rng(42)
    x = rng.standard_normal((37, 8, 7), dtype=np.float32)
    y = (x[:, -1, 0] > 0).astype(np.float32) if name == "p_buy" else x[:, -1, 1] * 10
    return x[:26], y[:26], x[26:], y[26:]


def read(path):
    return torch.load(path, map_location="cpu", weights_only=True)


@pytest.mark.parametrize("name", ["p_buy", "next_bps"])
def test_cpu_resume_matches_continuous_training(tmp_path, monkeypatch, name, params):
    full, partial = tmp_path / "полное", tmp_path / "возобновление"
    full.mkdir()
    partial.mkdir()
    data = examples(name)
    options = dict(name=name, signature="fold1")
    expected = pytorch.fit(*data, params, folder=full, **options)

    # Обрыв внутри записи третьей эпохи. Неполный файл не должен заменить вторую.
    original = torch.save

    def interrupt(state, stream):
        if state.get("epoch") == 3:
            stream.write(b"partial")
            raise KeyboardInterrupt
        original(state, stream)

    with monkeypatch.context() as patch:
        patch.setattr(torch, "save", interrupt)
        with pytest.raises(KeyboardInterrupt):
            pytorch.fit(*data, params, folder=partial, **options)
    assert read(partial / "last.ckpt")["epoch"] == 2
    assert not (partial / "best.pt").exists()
    # Проверяем данные и настройки даже при ошибочном повторе внешнего ID.
    changed = data[0].copy()
    changed[0, 0, 0] += 1
    with pytest.raises(ValueError, match="несовместима"):
        pytorch.fit(changed, *data[1:], params, folder=partial, resume=True, **options)
    with pytest.raises(ValueError, match="несовместима"):
        pytorch.fit(
            *data, dict(params, seed=99), folder=partial, resume=True, **options
        )
    torch.manual_seed(77)
    actual = pytorch.fit(*data, params, folder=partial, resume=True, **options)
    assert actual == expected
    for key in ("best", "model"):
        left, right = (read(d / "last.ckpt")[key] for d in (full, partial))
        for field in left:
            assert torch.equal(left[field], right[field])

    # Проверяем независимо, что лучшая эпоха восстановлена и прогноз в единицах цели.
    history = actual["history"]
    assert actual["best_epoch"] == 1 + np.argmin([row["validation"] for row in history])
    model = build_model(data[2].shape[-1], params)
    model.load_state_dict(read(partial / "best.pt"))
    model.eval()
    with torch.inference_mode():
        raw = model(torch.from_numpy(data[2]))
        expected_output = raw.sigmoid() if name == "p_buy" else raw
    prediction = pytorch.predict(data[2], params, name=name, folder=partial)
    np.testing.assert_allclose(prediction, expected_output.numpy(), atol=1e-6, rtol=0)
    np.testing.assert_array_equal(
        prediction, pytorch.predict(data[2], params, name=name, folder=full)
    )
    if name == "p_buy":
        error = torch.nn.functional.binary_cross_entropy_with_logits(
            raw, torch.from_numpy(data[3])
        ).item()
    else:
        error = np.mean((prediction - data[3]) ** 2)
    assert error == pytest.approx(history[actual["best_epoch"] - 1]["validation"])


def test_early_stop_is_final_even_when_best_pt_was_not_published(tmp_path, params):
    params.update(patience=1, learning_rate=0.01)
    x = np.ones((12, 8, 7), dtype=np.float32)
    y = np.ones(12, dtype=np.float32)
    options = dict(name="p_buy", folder=tmp_path, signature="early-stop")
    result = pytorch.fit(x, y, x, 1 - y, params, **options)
    assert result["best_epoch"] == 1
    assert result["last_epoch"] == 2
    (tmp_path / "best.pt").unlink()
    assert pytorch.fit(x, y, x, 1 - y, params, resume=True, **options) == result
    assert (tmp_path / "best.pt").is_file()


def test_corrupt_checkpoint_never_restarts_silently(tmp_path, params):
    options = dict(name="next_bps", folder=tmp_path, signature="fold1")
    data = examples("next_bps")
    pytorch.fit(*data, params, **options)
    last = tmp_path / "last.ckpt"
    state = read(last)
    state["epoch"] += 1
    torch.save(state, last)
    with pytest.raises(ValueError, match="история"):
        pytorch.fit(*data, params, resume=True, **options)
    last.write_bytes(last.read_bytes()[:64])
    with pytest.raises(ValueError, match="Повреждён"):
        pytorch.fit(*data, params, resume=True, **options)
    assert last.stat().st_size == 64


@pytest.mark.parametrize(
    "invalid",
    [
        {"layers": True},
        {"batch_size": 0},
        {"dropout": 1.0},
        {"patience": -1},
        {"learning_rate": float("nan")},
        {"optimizer": {"name": "adam", "betas": [1, 0]}},
        {"typo": 7},
    ],
)
def test_invalid_config(params, invalid):
    with pytest.raises(ValueError):
        pytorch.validate(params | invalid)
