# HUSH Live: demonstration

An interactive demonstration of the HUSH accelerator in the browser. It is backed by the real tools when the
local server runs.

| Screen | What it shows |
| --- | --- |
| Live inference | An N-MNIST test recording replayed window by window through the exact integer model of the hardware. Shows which 8-neuron sub-blocks sleep, the envelope against the threshold, the cycles each block takes and the output spike counts. A race compares BASE and HUSH on the same input (cycles from the exact cycle model of the RTL, energy = measured gate-level power × latency). |
| Verification | Bit-for-bit comparison of the browser model with stored RTL simulations: 40 digits per design, 900 results each. A shadow ungated update counts suppressed spikes over all 200 digits. With the server running, the page also simulates any digit (including a drawn one) on the RTL, and runs the random RTL regression, the property tests, the full-width formal proof and the proof of an unsafe mutant. |
| Results | Accuracy against latency, energy split, speedup against input activity, published designs. |
| Architecture | Clickable block diagram and resources. |
| Write a number | Experimental: a number from 0 to 99 written on the pad is split into its digits by their strokes; each digit is normalised like MNIST, turned into camera events by a sensor model calibrated against the real recordings (`calibrate_events.py`) and classified in its own inference. On 1,000 MNIST test digits converted this way: HUSH 91.2 %, BASE 95.7 % (real recordings of the same digits: 95.3 %, 98.1 %). Hand-written test in the browser: all 100 numbers 00–99 (normal, close and very close spacing) and 0–9 read correctly on both designs. |

## Files

| File | Purpose |
| --- | --- |
| `index.html` | The page (self-contained apart from the two data files). |
| `data/demo_data.js` | Weights of BASE (`results/nmnist_T100_ft12_ctrl`) and HUSH gentle (`results/nmnist_T100_mf_e05_d025_ep12`), 200 N-MNIST test recordings, and the RTL results of the first 40 for both designs. Built by `build_data.py`, which checks every stored RTL result against the golden model. |
| `data/logs.js` | Recorded output of the four test suites, shown when no server is running. Built by `record_logs.py`. |
| `serve.py` | Local server: serves the page and runs Icarus Verilog, pytest and SymbiYosys on request. |
| `calibrate_events.py` | Measures the N-MNIST saccade trajectory from the real recordings and validates the drawing converter on MNIST test images. |

## Running it on the laptop

The page alone needs no installation: open `index.html` from a local web server, or use the published copy.
The live runs need the tools. The simplest set-up runs everything inside WSL (Ubuntu). The commands below are
the ones used to build and test the demo on Ubuntu 24.04, the default WSL distribution. They have not been run
on your laptop yet.

```
# inside WSL (Ubuntu), once
sudo apt update
sudo apt install -y iverilog yosys git make python3-pip
pip install --break-system-packages numpy pytest hypothesis
git clone --depth 1 --branch yosys-0.33 https://github.com/YosysHQ/sby.git /tmp/sby
sudo make -C /tmp/sby install

# every time
cd /mnt/c/<path to your SNN_BTP checkout>
python3 demo/serve.py
```

Then open http://localhost:8765 in the Windows browser. The badge at the top turns green ("Live tools connected").
If the browser cannot reach the server, start it with `HUSH_HOST=0.0.0.0 python3 demo/serve.py`.

Check it once before the meeting: Verification → "Simulate this digit on the RTL now" (about 5 s) and
"Formal proof, full width" (about 1 minute).

## Rebuilding the data

```
DATA_DIR=<folder containing NMNIST/> python3 demo/build_data.py --n 200 --rtl 40   # about 3 minutes
python3 demo/record_logs.py                                                       # about 2 minutes
```
