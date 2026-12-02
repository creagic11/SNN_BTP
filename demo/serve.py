"""Local server of the HUSH demo: serves demo/ and runs the real tools on this computer.

    python demo/serve.py            # then open http://localhost:8765

Endpoints used by the page:
  GET  /api/ping              which tools were found (Icarus Verilog; SymbiYosys natively or through WSL)
  POST /api/rtl               {"design": "base"|"hush", "act": [[input indices of window 0], ...]}
                              simulates the whole network (rtl/hush_net.sv) in Icarus Verilog on that input and
                              returns the hash of every block result, the class and the cycle count
  GET  /api/run?job=<name>    streams the output of: regress (80 random RTL-vs-golden layers), pytest (property
                              tests), formal (full-width proof), mutant (the proof of an unsafe mutant, must FAIL)
Needs: Python 3 with NumPy, Icarus Verilog on PATH; for the formal jobs, SymbiYosys on PATH or inside WSL.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rtl" / "sim"))
sys.path.insert(0, str(HERE))
from build_data import NETS, fnv, load  # noqa: E402
from run_net import compile_net, pad_out, parse_words, write_net_mems  # noqa: E402

PORT = int(os.environ.get("HUSH_PORT", "8765"))
HOST = os.environ.get("HUSH_HOST", "127.0.0.1")
NEV_MAX = 20000
PY = sys.executable


def sby_cmd():
    if shutil.which("sby"):
        return ["sby"], False
    if os.name == "nt" and shutil.which("wsl"):
        r = subprocess.run(["wsl", "which", "sby"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return ["wsl", "sby"], True
    return None, False


SBY, VIA_WSL = sby_cmd()


def formal_copy() -> Path:
    """The proofs run in a temporary copy, so the result folders tracked in formal/ are left untouched."""
    t = Path(tempfile.mkdtemp(prefix="hush_formal_"))
    (t / "formal").mkdir()
    (t / "rtl").mkdir()
    for f in (ROOT / "formal").glob("*.s*"):
        if f.suffix in (".sv", ".sby"):
            shutil.copy(f, t / "formal" / f.name)
    shutil.copy(ROOT / "rtl" / "hush_arith.sv", t / "rtl" / "hush_arith.sv")
    return t / "formal"


JOBS = {
    "regress": ([PY, "-u", "rtl/sim/regress.py", "--n", "80"], ROOT),
    "pytest": ([PY, "-m", "pytest", "-v", "-p", "no:cacheprovider", "tests/"], ROOT),
    "formal": ((SBY or ["sby"]) + ["-f", "fv_width.sby", "m578"], formal_copy),
    "mutant": ((SBY or ["sby"]) + ["-f", "fv_width_mut.sby", "m578"], formal_copy),
}


def job(name):
    cmd, cwd = JOBS[name]
    return cmd, (cwd() if callable(cwd) else cwd)


VERDICT = {
    ("formal", True): "\nVERDICT: PASS. The safety properties hold for every value at the real bit widths (16-bit V, 18-bit accumulators).\n",
    ("formal", False): "\nVERDICT: the proof did not pass; see the log above.\n",
    ("mutant", False): "\nVERDICT: FAIL, as it must. The mutant lets a neuron's drive exceed the proxy bound D_c, and the solver finds an "
                       "input that breaks safety.\n",
    ("mutant", True): "\nVERDICT: the unsafe mutant was NOT caught; check the set-up.\n",
}


class Sim:
    """One compiled simulator per design, reused for every request."""

    def __init__(self):
        self.lock = threading.Lock()
        self.dir = Path(tempfile.mkdtemp(prefix="hush_demo_"))
        self.nets = {}

    def get(self, design):
        if design not in self.nets:
            z, W1, W2, gate, mf = load(design)
            d = self.dir / design
            d.mkdir(exist_ok=True)
            nout = W2.shape[1]
            exe = compile_net(d, M1=W1.shape[0], N1=W1.shape[1], N2=32, NOUT=nout, T=int(z["T"]), K=int(z["k"]),
                              THETA=int(z["theta"]), THETA_H=int(z["theta"]), GATE=gate, MF=mf, NEV1=NEV_MAX,
                              NEV2=4096, FIFO_D=32)
            self.nets[design] = (exe, d, W1, pad_out(W2, nout), int(z["T"]))
        return self.nets[design]

    def run(self, design, act):
        with self.lock:
            exe, d, W1, Wo, T = self.get(design)
            if len(act) != T:
                raise ValueError(f"expected {T} windows")
            S = np.zeros((T, W1.shape[0]), np.int64)
            for t, a in enumerate(act):
                S[t, [int(j) for j in a]] = 1
            if int(S.sum()) > NEV_MAX:
                raise ValueError("too many events")
            write_net_mems(d, W1, Wo, S)
            r = subprocess.run(["vvp", "-n", str(exe)], cwd=d, capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(r.stdout[-500:] + r.stderr[-500:])
            G = W1.shape[1] // 32
            hid, out, cls, cyc = [0] * (T * G), [0] * T, -1, -1
            for line in (d / "net_out.txt").read_text().splitlines():
                f = line.split()
                if f[0] == "A":
                    hid[int(f[1]) * G + int(f[2])] = fnv(*parse_words(f[3], f[4]))
                elif f[0] == "B":
                    out[int(f[1])] = fnv(*parse_words(f[2], f[3]))
                elif f[0] == "R":
                    cls, cyc = int(f[1]), int(f[2])
            return {"hid": hid, "out": out, "cls": cls, "cycles": cyc}


SIM = Sim()


class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(HERE), **k)

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/ping":
            return self._json({"ok": True, "iverilog": bool(shutil.which("iverilog")), "sby": bool(SBY), "via_wsl": VIA_WSL})
        if u.path == "/api/run":
            job = parse_qs(u.query).get("job", [""])[0]
            if job not in JOBS:
                return self._json({"error": "unknown job"}, 404)
            cmd, cwd = globals()["job"](job)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            where = "." if cwd == ROOT else ("formal/ (temporary copy)" if "hush_formal_" in str(cwd) else str(cwd))
            self.wfile.write((f"$ {' '.join(Path(cmd[0]).name if i == 0 else c for i, c in enumerate(cmd))}   (in {where})\n").encode())
            try:
                p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     env={**os.environ, "PYTHONUNBUFFERED": "1"})
                for line in p.stdout:
                    self.wfile.write(line.encode())
                    self.wfile.flush()
                rc = p.wait()
                self.wfile.write(f"\n[exit code {rc}]\n".encode())
                if job in ("formal", "mutant"):
                    self.wfile.write(VERDICT[(job, rc == 0)].encode())
            except (FileNotFoundError, OSError) as e:
                self.wfile.write(f"could not start: {e}\n".encode())
            return
        return super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path != "/api/rtl":
            return self._json({"error": "not found"}, 404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            if body.get("design") not in NETS:
                raise ValueError("design must be base or hush")
            return self._json(SIM.run(body["design"], body["act"]))
        except Exception as e:  # noqa: BLE001 (reported to the page)
            return self._json({"error": str(e)}, 400)


def main():
    print(f"HUSH demo on http://localhost:{PORT}  (Icarus: {bool(shutil.which('iverilog'))}, "
          f"SymbiYosys: {bool(SBY)}{' via WSL' if VIA_WSL else ''})")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()


if __name__ == "__main__":
    main()
