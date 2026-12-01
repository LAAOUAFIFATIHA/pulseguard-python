"""Small neural network (4 -> 12 -> 6) that classifies 10 s blocks of signal.

Written with NumPy only: dataset from the simulator, training with Adam,
evaluation split by session, and export to a C header for the shirt's chip.

    python -m pulseguard.ml          # train, print the accuracy, save the model
"""
from __future__ import annotations

import random
from pathlib import Path

import numpy as np

from .anomaly import r_peaks
from .simulator import ACCEL_RATE, ECG_RATE, EcgSimulator, SensorSimulator

FEATURES = ["hr_bpm", "rr_cv", "ecg_std_mv", "accel_std_g"]
CLASSES = ["brady", "electrodeOff", "exercise", "irregular", "rest", "tachy"]
HIDDEN = 12
BLOCK_SEC = 10
MODEL_DIR = Path(__file__).resolve().parent.parent / "ml"
MODEL_PATH = MODEL_DIR / "model.npz"


def features(ecg, accel, sample_rate: int = ECG_RATE) -> list[float]:
    """The 4 numbers the network looks at, from one block of ECG and accelerometer."""
    ecg = np.asarray(ecg, dtype=float)
    rr = np.diff(r_peaks(ecg, sample_rate))
    hr = 60.0 / rr.mean() if len(rr) else 0.0
    cv = rr.std() / rr.mean() if len(rr) > 1 else 0.0
    accel = np.asarray(accel if len(accel) else [1.0], dtype=float)
    return [hr, cv, float(ecg.std()), float(accel.std())]


# ── Dataset ──────────────────────────────────────────────────────────────────
def make_dataset(sessions_per_class: int = 30, seconds: int = 120, seed: int = 1):
    """Simulated sessions cut into 10 s blocks. Returns x, y (class index), groups (session id)."""
    x, y, groups = [], [], []
    session = 0
    for label in CLASSES:
        for _ in range(sessions_per_class):
            session += 1
            rnd = random.Random(seed * 7919 + session)
            ecg_sim = EcgSimulator(label, seed=seed * 1000 + session)
            scenario = ecg_sim.scenario
            # each "person" has a slightly different heart rate (+/- 12 %)
            hr = scenario.hr * (0.88 + 0.24 * rnd.random())
            ecg_sim.scenario = type(scenario)(**{**scenario.__dict__, "hr": hr})
            ecg_sim.hr = hr
            body = SensorSimulator(seed=seed * 1000 + session)
            for _ in range(seconds // BLOCK_SEC):
                ecg = ecg_sim.generate(BLOCK_SEC)
                accel, _ = body.generate(BLOCK_SEC, ecg_sim.scenario)
                x.append(features(ecg, accel))
                y.append(CLASSES.index(label))
                groups.append(session)
    return np.array(x), np.array(y), np.array(groups)


# ── Network ──────────────────────────────────────────────────────────────────
def forward(p: dict, x: np.ndarray):
    h = np.maximum(0, x @ p["w1"] + p["b1"])
    z = h @ p["w2"] + p["b2"]
    z = z - z.max(axis=1, keepdims=True)
    prob = np.exp(z) / np.exp(z).sum(axis=1, keepdims=True)
    return h, prob


def train(x: np.ndarray, y: np.ndarray, n_classes: int, epochs: int = 2000, lr: float = 0.05, seed: int = 0) -> dict:
    """Full-batch gradient descent with Adam and a softmax cross-entropy loss."""
    rng = np.random.default_rng(seed)
    p = {
        "w1": rng.normal(0, 0.5, (x.shape[1], HIDDEN)),
        "b1": np.zeros(HIDDEN),
        "w2": rng.normal(0, 0.5, (HIDDEN, n_classes)),
        "b2": np.zeros(n_classes),
    }
    target = np.eye(n_classes)[y]
    m = {k: np.zeros_like(v) for k, v in p.items()}
    v = {k: np.zeros_like(val) for k, val in p.items()}
    for step in range(1, epochs + 1):
        h, prob = forward(p, x)
        d2 = (prob - target) / len(x)
        d1 = (d2 @ p["w2"].T) * (h > 0)
        grads = {"w1": x.T @ d1, "b1": d1.sum(0), "w2": h.T @ d2, "b2": d2.sum(0)}
        for k, g in grads.items():
            m[k] = 0.9 * m[k] + 0.1 * g
            v[k] = 0.999 * v[k] + 0.001 * g * g
            p[k] -= lr * (m[k] / (1 - 0.9**step)) / (np.sqrt(v[k] / (1 - 0.999**step)) + 1e-8)
    return p


def split_by_session(y, groups, test_share: float = 0.3, seed: int = 1) -> np.ndarray:
    """True for test blocks. A session is never in both sets."""
    rng = np.random.default_rng(seed)
    test_ids = []
    for c in np.unique(y):
        ids = np.unique(groups[y == c])
        rng.shuffle(ids)
        test_ids += list(ids[: max(1, int(test_share * len(ids)))])
    return np.isin(groups, test_ids)


class Classifier:
    """Trained network + normalisation, ready to predict."""

    def __init__(self, params: dict, mean: np.ndarray, std: np.ndarray):
        self.p, self.mean, self.std = params, mean, std

    def predict(self, feats) -> tuple[str, float]:
        x = (np.asarray(feats, dtype=float)[None, :] - self.mean) / self.std
        prob = forward(self.p, x)[1][0]
        k = int(prob.argmax())
        return CLASSES[k], float(prob[k])

    def save(self, path: Path = MODEL_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, mean=self.mean, std=self.std, **self.p)

    @classmethod
    def load(cls, path: Path = MODEL_PATH) -> "Classifier | None":
        if not path.exists():
            return None
        d = np.load(path)
        return cls({k: d[k] for k in ("w1", "b1", "w2", "b2")}, d["mean"], d["std"])


def fit(sessions_per_class: int = 30, verbose: bool = True) -> tuple[Classifier, float]:
    x, y, groups = make_dataset(sessions_per_class)
    test = split_by_session(y, groups)
    mean, std = x[~test].mean(0), x[~test].std(0) + 1e-6
    p = train((x[~test] - mean) / std, y[~test], len(CLASSES))
    pred = forward(p, (x[test] - mean) / std)[1].argmax(1)
    accuracy = float((pred == y[test]).mean())
    if verbose:
        print(f"Blocks: {(~test).sum()} train, {test.sum()} test")
        print(f"Test accuracy: {100 * accuracy:.1f} %\n")
        print("Confusion matrix (rows = truth, columns = prediction)")
        print(" " * 14 + " ".join(f"{c[:8]:>8}" for c in CLASSES))
        for i, c in enumerate(CLASSES):
            row = [int(((y[test] == i) & (pred == j)).sum()) for j in range(len(CLASSES))]
            print(f"{c:<14}" + " ".join(f"{n:>8}" for n in row))
    return Classifier(p, mean, std), accuracy


# ── Export to C (for the shirt's microcontroller) ────────────────────────────
def _c_array(name, values) -> str:
    flat = ", ".join(f"{float(v):.7g}f" for v in np.ravel(values))
    return f"static const float {name}[{np.size(values)}] = {{{flat}}};\n"


def export_c(model: Classifier, path: Path = MODEL_DIR / "pulseguard_model.h") -> Path:
    p = model.p
    labels = ", ".join(f'"{c}"' for c in CLASSES)
    code = (
        "// Generated by pulseguard/ml.py. Do not edit.\n"
        f"// Features, in order: {', '.join(FEATURES)} (computed over 10 s)\n"
        "#pragma once\n\n"
        f"#define PG_FEATURES {len(FEATURES)}\n#define PG_CLASSES {len(CLASSES)}\n"
        f"static const char *const PG_LABELS[PG_CLASSES] = {{{labels}}};\n\n"
    )
    code += _c_array("PG_MEAN", model.mean) + _c_array("PG_STD", model.std)
    code += _c_array("PG_W1", p["w1"]) + _c_array("PG_B1", p["b1"])
    code += _c_array("PG_W2", p["w2"]) + _c_array("PG_B2", p["b2"])
    code += f"""
// Returns the index of the most likely class in PG_LABELS.
static inline int pulseguard_predict(const float x[PG_FEATURES]) {{
  float h[{HIDDEN}];
  for (int j = 0; j < {HIDDEN}; j++) {{
    float s = PG_B1[j];
    for (int i = 0; i < PG_FEATURES; i++) s += (x[i] - PG_MEAN[i]) / PG_STD[i] * PG_W1[i * {HIDDEN} + j];
    h[j] = s > 0 ? s : 0;
  }}
  int best = 0;
  float bestScore = 0;
  for (int k = 0; k < PG_CLASSES; k++) {{
    float s = PG_B2[k];
    for (int j = 0; j < {HIDDEN}; j++) s += h[j] * PG_W2[j * PG_CLASSES + k];
    if (k == 0 || s > bestScore) {{ best = k; bestScore = s; }}
  }}
  return best;
}}
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")
    return path


if __name__ == "__main__":
    model, _ = fit()
    model.save()
    header = export_c(model)
    size = sum(v.size for v in model.p.values()) * 4
    print(f"\nSaved {MODEL_PATH.name} and {header.name} ({size} bytes of weights)")
