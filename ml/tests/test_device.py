"""Training runs on a GPU when there is one and always hands back CPU weights (they must load on machines without a GPU)."""

import numpy as np
import torch
from torch import nn

from cardiotic_ml.train_utils import TrainConfig, cpu_state, device, predict_logits, train


class Tiny(nn.Module):
    def __init__(self):
        super().__init__()
        self.f = nn.Sequential(nn.Linear(8, 16), nn.ReLU(), nn.Linear(16, 2))

    def forward(self, x):
        return self.f(x)


def _data(n=256, seed=0):
    g = np.random.default_rng(seed)
    x = g.normal(size=(n, 8)).astype(np.float32)
    y = (x[:, 0] + x[:, 1] > 0).astype(np.int64)
    return torch.from_numpy(x), torch.from_numpy(y)


def test_cpu_can_be_forced(monkeypatch):
    monkeypatch.setenv("CARDIOTIC_DEVICE", "cpu")
    assert device().type == "cpu"


def test_training_learns_and_returns_cpu_weights():
    x, y = _data()
    xv, yv = _data(128, 1)
    m, info = train(Tiny(), (x,), y, (xv,), yv.numpy(), ["a", "b"], TrainConfig(epochs=8, batch_size=32, lr=1e-2))
    assert info["best_val_macro_f1"] > 0.85 and info["device"] in ("cpu", "cuda")
    assert all(p.device.type == "cpu" for p in m.parameters())  # saved and exported weights load anywhere
    assert all(v.device.type == "cpu" for v in cpu_state(m).values())
    logits = predict_logits(m, (xv,))
    assert logits.shape == (128, 2) and next(m.parameters()).device.type == "cpu"  # prediction leaves the model where it was
