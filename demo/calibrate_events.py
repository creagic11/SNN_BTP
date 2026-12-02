"""Calibration of the demo's drawing-to-events converter against the real N-MNIST recordings.

N-MNIST test recording Test/<class>/<n>.bin was made from MNIST test image n - 1, so every real recording can be
paired with the image it was made from. Two steps:

    DATA_DIR=<folder with NMNIST/ and mnist_test_img.npy> python demo/calibrate_events.py trajectory
        Registers the events of each 20 ms slice against the edges of the shifted MNIST image (200 recordings)
        and prints where the image sits over time: the saccade triangle and its timing.
    DATA_DIR=... python demo/calibrate_events.py validate --n 1000
        Converts MNIST test images with the calibrated sensor model, classifies them with BASE and HUSH gentle,
        and compares with the real recordings of the same images.

mnist_test_img.npy is the MNIST test set (t10k-images-idx3-ubyte) as a (10000, 28, 28) uint8 array.

Result (2 Dec 2026): saccade triangle (0.5, 0.5) -> (2.0, 6.5) -> (5.5, 1.5) -> back, in pixels of the image's
top-left corner, saccades at 5-88, 100-205 and 215-298 ms with a speed-up-and-slow-down profile. The polarity
of tonic's N-MNIST is p = 0 for brighter, p = 1 for darker. Best setting: the triangle scaled by 1.15,
log-intensity threshold 0.35, intensity offset 0.3. On 1,000 MNIST test images: HUSH 91.2 % (real recordings of
the same images: 95.3 %), BASE 95.7 % (98.1 %). demo/index.html uses exactly this model; the page's converter was
checked to give identical events to emulate() below on 20 images.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = Path(os.environ.get("DATA_DIR", Path.home() / "data"))

V_MEASURED = [(0.5, 0.5), (2.0, 6.5), (5.5, 1.5), (0.5, 0.5)]
V = [(0.5, 0.5), (2.225, 7.4), (6.25, 1.65), (0.5, 0.5)]          # measured triangle scaled by 1.15 about its start
S = [(5, 88), (100, 205), (215, 298)]
C, EPS = 0.35, 0.3


def path(ms, V=V, S=S):
    for k, (a, b) in enumerate(S):
        if ms < a:
            return V[k]
        if ms <= b:
            u = (ms - a) / (b - a)
            s = 10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5
            return (V[k][0] + (V[k + 1][0] - V[k][0]) * s, V[k][1] + (V[k + 1][1] - V[k][1]) * s)
    return V[3]


_Y, _X = np.mgrid[0:34, 0:34].astype(np.float64)


def sample(I, dx, dy):
    Xs, Ys = _X - dx, _Y - dy
    x0, y0 = np.floor(Xs).astype(int), np.floor(Ys).astype(int)
    fx, fy = Xs - x0, Ys - y0

    def g(a, b):
        ok = (a >= 0) & (a <= 27) & (b >= 0) & (b <= 27)
        out = np.zeros(a.shape)
        out[ok] = I[b[ok], a[ok]]
        return out
    return g(x0, y0) * (1 - fx) * (1 - fy) + g(x0 + 1, y0) * fx * (1 - fy) + g(x0, y0 + 1) * (1 - fx) * fy + g(x0 + 1, y0 + 1) * fx * fy


def emulate(I, C=C, eps=EPS, V=V, S=S, T=100):
    """28x28 image in [0, 1] -> (T, 578) raster of pooled camera events, as the page computes it."""
    I = np.asarray(I, np.float64)
    ras = np.zeros((T, 578), np.uint8)
    ref = None
    for ms in range(300):
        dx, dy = path(ms + 0.5, V, S)
        L = np.log(eps + sample(I, dx, dy))
        if ref is None:
            ref = L
            continue
        d = L - ref
        up, dn = d > C, d < -C
        t = min(T - 1, ms // 3)
        for m, pol in ((up, 0), (dn, 1)):
            ys, xs = np.nonzero(m)
            ras[t, pol * 289 + (ys // 2) * 17 + xs // 2] = 1
        ref = np.where(up | dn, L, ref)
    return ras


def dataset():
    import tonic
    ds = tonic.datasets.NMNIST(save_to=str(DATA), train=False)
    idx = [int(p.replace("\\", "/").split("/")[-1][:5]) - 1 for p in ds.data]
    img = np.load(DATA / "mnist_test_img.npy").astype(np.float64) / 255
    return ds, idx, img


def trajectory(n=200):
    from scipy.ndimage import shift as nshift
    ds, idx, img = dataset()
    ks = np.random.default_rng(1).choice(len(ds), n, replace=False)
    grid = [(dx / 2, dy / 2) for dx in range(15) for dy in range(15)]
    bins = [(t, t + 20000) for t in range(0, 300000, 20000)]
    score = np.zeros((len(bins), len(grid)))
    for k in ks:
        ev, _ = ds[k]
        F0 = np.zeros((34, 34))
        F0[:28, :28] = img[idx[k]]
        E = []
        for dx, dy in grid:
            gy, gx = np.gradient(nshift(F0, (dy, dx), order=1))
            g = np.hypot(gx, gy)
            E.append(((g - g.mean()) / (g.std() + 1e-9)).ravel())
        E = np.array(E)
        for b, (t0, t1) in enumerate(bins):
            e = ev[(ev["t"] >= t0) & (ev["t"] < t1)]
            if len(e) < 20:
                continue
            A = np.zeros((34, 34))
            np.add.at(A, (e["y"], e["x"]), 1)
            a = A.ravel()
            score[b] += E @ ((a - a.mean()) / (a.std() + 1e-9))
    for b, (t0, t1) in enumerate(bins):
        j = score[b].argmax()
        print(f"{t0 // 1000:3d}-{t1 // 1000:3d} ms  image top-left at ({grid[j][0]:.1f}, {grid[j][1]:.1f})")


def validate(n=1000):
    from golden.hush import LIFParams, predict, run_gated, run_ref
    from scripts.measure_rho import pad_hidden
    ds, idx, img = dataset()

    def net(p):
        z = np.load(ROOT / p)
        W1, W2, _ = pad_hidden(z["W0"].astype(np.int64), z["W1"].astype(np.int64), 32)
        return W1, W2
    NB, NH = net("results/nmnist_T100_ft12_ctrl/weights.npz"), net("results/nmnist_T100_mf_e05_d025_ep12/weights.npz")
    pg = LIFParams(k=4, theta=64, b_env=8, b_blk=32, asleep_drive="mean")
    pr = LIFParams(k=4, theta=64, b_env=8, b_blk=32)
    po = LIFParams(k=4, theta=64, b_env=32, b_blk=32)

    def cls(S, W, gated):
        h = run_gated(W[0], S.astype(np.int64), pg, shadow=False) if gated else run_ref(W[0], S.astype(np.int64), pr)
        return predict(run_ref(W[1], h.spikes.astype(np.int64), po))

    def real(k):
        ev, _ = ds[k]
        ev = ev[ev["t"] < 300000]
        r = np.zeros((100, 578), np.uint8)
        r[ev["t"] * 100 // 300000, ev["p"] * 289 + (ev["y"] // 2) * 17 + ev["x"] // 2] = 1
        return r
    ks = np.random.default_rng(7).choice(len(ds), n, replace=False)
    res = {"emu_hush": 0, "emu_base": 0, "real_hush": 0, "real_base": 0}
    per = np.zeros((10, 2))
    for k in ks:
        y = ds[k][1]
        e, r = emulate(img[idx[k]]), real(k)
        h = cls(e, NH, True) == y
        res["emu_hush"] += h
        res["emu_base"] += cls(e, NB, False) == y
        res["real_hush"] += cls(r, NH, True) == y
        res["real_base"] += cls(r, NB, False) == y
        per[y] += (1, h)
    out = {k: v / n for k, v in res.items()} | {"n": n, "per_digit_hush": (per[:, 1] / per[:, 0]).round(3).tolist()}
    print(json.dumps(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["trajectory", "validate"])
    ap.add_argument("--n", type=int, default=1000)
    a = ap.parse_args()
    trajectory(min(a.n, 200)) if a.step == "trajectory" else validate(a.n)
