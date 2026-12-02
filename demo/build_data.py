"""Build the data file of the HUSH demo (demo/data/demo_data.js).

    DATA_DIR=<folder holding NMNIST/> python demo/build_data.py --n 200 --rtl 40

Contents:
  - the INT8 weights of the two networks shown in the demo: BASE (22-epoch ungated network, run on the
    gate-off hardware) and HUSH gentle (12-epoch gated network, run on the gated hardware);
  - n N-MNIST test recordings (the same seed-0 order as every other script), as the active pooled inputs of
    each 3 ms window, with their labels;
  - for the first `rtl` recordings: the result of the RTL simulation of the whole network (Icarus Verilog,
    rtl/hush_net.sv) for both designs: a 32-bit FNV-1a hash of every hidden-layer block result (spikes and
    potentials of 32 neurons) and of every output-layer result, the predicted class and the cycle count.
    Every RTL result is checked here against the golden model before it is stored; the page later checks its
    own JavaScript model against the stored RTL hashes.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rtl" / "sim"))
from scripts.measure_rho import pad_hidden, test_rasters  # noqa: E402
from run_net import compile_net, golden, pad_out, parse_words, write_net_mems  # noqa: E402
from net_cycle_model import net_cycles  # noqa: E402

NETS = {
    "base": ("results/nmnist_T100_ft12_ctrl/weights.npz", 0, 0),       # weights, GATE, MF
    "hush": ("results/nmnist_T100_mf_e05_d025_ep12/weights.npz", 1, 1),
}


def fnv(sp: np.ndarray, v: np.ndarray) -> int:
    """FNV-1a over 4 bytes of spike bits then 32 x 16-bit potentials (little endian). Same in the page."""
    h = 0x811C9DC5
    word = int(sum(int(b) << i for i, b in enumerate(sp)))
    data = word.to_bytes(4, "little") + b"".join(int(x & 0xFFFF).to_bytes(2, "little") for x in v)
    for byte in data:
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def load(name):
    path, gate, mf = NETS[name]
    z = np.load(ROOT / path)
    W1, W2, _ = pad_hidden(z["W0"].astype(np.int64), z["W1"].astype(np.int64), 32)
    return z, W1, W2, gate, mf


def rtl_run(exe, d, W1, Wo, S, k, theta, gate, mf, nout):
    import subprocess
    write_net_mems(d, W1, Wo, S)
    r = subprocess.run(["vvp", "-n", str(exe)], cwd=d, capture_output=True, text=True)
    if "TIMEOUT" in r.stdout or r.returncode:
        raise RuntimeError(r.stdout[-800:] + r.stderr[-800:])
    lines = (d / "net_out.txt").read_text().splitlines()
    T, G = S.shape[0], W1.shape[1] // 32
    hh = np.zeros((T, G), np.uint32)
    ho = np.zeros(T, np.uint32)
    for l in lines:
        f = l.split()
        if f[0] == "A":
            sp, v = parse_words(f[3], f[4])
            hh[int(f[1]), int(f[2])] = fnv(sp, v)
        elif f[0] == "B":
            sp, v = parse_words(f[2], f[3])
            ho[int(f[1])] = fnv(sp, v)
        elif f[0] == "R":
            cls, cyc = int(f[1]), int(f[2])
    # golden check of every stored result
    h, o, gcls = golden(W1, Wo, S, k, theta, gate, mf, nout)
    for t in range(T):
        assert ho[t] == fnv(o.spikes[t, :32], o.V[t, :32]), ("output", t)
        for b in range(G):
            assert hh[t, b] == fnv(h.spikes[t, 32 * b:32 * b + 32], h.V[t, 32 * b:32 * b + 32]), ("hidden", t, b)
    assert cls == gcls
    mc, _, _ = net_cycles(S.sum(1).astype(np.int64), h.awake_blk, bool(gate or mf), h.spikes.astype(np.int64), nout)
    assert mc == cyc, (mc, cyc)
    return dict(cls=cls, cycles=cyc, hid=b64(hh), out=b64(ho))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--rtl", type=int, default=40)
    ap.add_argument("--out", default=str(ROOT / "demo" / "data" / "demo_data.js"))
    a = ap.parse_args()
    nets = {k: load(k) for k in NETS}
    z0 = nets["hush"][0]
    k, theta, T = int(z0["k"]), int(z0["theta"]), int(z0["T"])
    rasters, Y = test_rasters(z0, a.n)
    out = {"meta": {"k": k, "theta": theta, "T": T, "M": 578, "N": 256, "nout": 10,
                    "source": "N-MNIST test set, seed-0 order (scripts/measure_rho.py test_rasters)"},
           "nets": {}, "samples": [], "rtl": {"base": {}, "hush": {}}}
    for name, (z, W1, W2, gate, mf) in nets.items():
        assert int(z["k"]) == k and int(z["theta"]) == theta
        out["nets"][name] = {"W0": b64(W1.astype(np.int8)), "W1": b64(W2.astype(np.int8)), "gate": gate, "mf": mf,
                             "file": NETS[name][0]}
    for S, y in zip(rasters, Y):
        idx = [np.flatnonzero(S[t]).astype(np.uint16) for t in range(T)]
        cnt = np.array([len(i) for i in idx], np.uint16)
        out["samples"].append({"label": int(y), "cnt": b64(cnt), "idx": b64(np.concatenate(idx))})
    with tempfile.TemporaryDirectory() as td:
        for name, (z, W1, W2, gate, mf) in nets.items():
            d = Path(td) / name
            d.mkdir()
            nout = W2.shape[1]
            Wo = pad_out(W2, nout)
            nev = max(1, max(int(S.sum()) for S in rasters[:a.rtl]))
            exe = compile_net(d, M1=W1.shape[0], N1=W1.shape[1], N2=32, NOUT=nout, T=T, K=k, THETA=theta,
                              THETA_H=theta, GATE=gate, MF=mf, NEV1=nev, NEV2=4096, FIFO_D=32)
            for i, S in enumerate(rasters[:a.rtl]):
                out["rtl"][name][i] = rtl_run(exe, d, W1, Wo, S.astype(np.int64), k, theta, gate, mf, nout)
                print(name, i, out["rtl"][name][i]["cls"], out["rtl"][name][i]["cycles"], flush=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text("window.HUSH_DATA = " + json.dumps(out, separators=(",", ":")) + ";\n")
    print("wrote", a.out, Path(a.out).stat().st_size // 1024, "KiB")


if __name__ == "__main__":
    main()
