#!/usr/bin/env python3
"""The phase as measured: measure_phase_shift.py's phase sweeps with even and with calibrated tables.

    plot_phase_shift.py OUT.png --even DIR [DIR ...] --calibrated DIR [DIR ...] [--show]
                        [--names "even tables" "calibrated tables"]

The secondary high side's turn on against the primary's: its error from the phase set, less the
mean (the pins' fixed difference), and the step from phase to phase. The statistics (json) have
every edge of the secondary, the primary's edges (still: the measurement's own noise), and the
fixed offsets. rms errors also with the noise taken off, found from the runs' disagreement.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves it out
from plot_linearity import GREEN, INK, INK2, ORANGE, SURFACE, legend, panel, style  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--even", nargs="+", required=True)
ap.add_argument("--calibrated", nargs="+", required=True)
ap.add_argument("--show", action="store_true")
ap.add_argument("--names", nargs=2, default=("even tables", "calibrated tables"), help="the two, in the plot")
a = ap.parse_args()
EDGES = ("3_rise", "3_fall", "4_rise", "4_fall", "2_rise", "2_fall", "1_fall")
HALF = 626 * 8000 / 2


def load(dirs):
    S = [json.load(open(os.path.join(d, "phase.json"))) for d in dirs]
    x = np.array([p["phase_ps"] for p in S[0]["points"]])
    dead = S[0]["deadtime"] * 8000 / 2048
    # each edge's place from the primary high side's turn on
    want = {"3_rise": x, "3_fall": x + HALF - dead, "4_rise": x + HALF, "4_fall": x - dead,
            "2_rise": HALF + 0 * x, "2_fall": -dead + 0 * x, "1_fall": HALF - dead + 0 * x}
    e = {}
    for k in EDGES:
        got = np.array([[p[k]["ps"] for p in s["points"]] for s in S])
        e[k] = (got - want[k] + HALF) % (2 * HALF) - HALF
    return x, e


stats, err = {}, {}
for name, dirs in (("even", a.even), ("calibrated", a.calibrated)):
    x, e = load(dirs)
    stats[name] = {}
    for k, v in e.items():
        r = v - v.mean(axis=1, keepdims=True)
        m, n = r.mean(axis=0), len(r)
        noise = np.sqrt(r.var(axis=0, ddof=1).mean() / n) if n > 1 else 0.0
        stats[name][k] = {"offset_ps": round(float(v.mean())), "error_ps": [round(m.min()), round(m.max())],
                          "rms_ps": round(float(m.std()), 1), "noise_rms_ps": round(float(noise), 1),
                          "rms_less_noise_ps": round(float(np.sqrt(max(0.0, m.var() - noise ** 2))), 1)}
        if k == "3_rise":
            err[name] = m
            s = np.diff(m + x)
            stats[name]["phase_step_ps"] = [round(s.min()), round(s.max())]
            stats[name]["steps_backwards"] = int((s <= 0).sum())
print(json.dumps(stats))

import matplotlib  # noqa: E402
matplotlib.use("TkAgg" if a.show else "Agg")
import matplotlib.pyplot as plt  # noqa: E402

style(plt)
fig, axes = plt.subplots(2, 1, figsize=(8, 7), dpi=100, sharex=True)
fig.patch.set_facecolor(SURFACE)
for ax in axes:
    panel(ax)
fig.suptitle("Phase shift through the delay lines", x=0.065, ha="left", fontsize=13, fontweight="bold", color=INK)
step = np.diff(x).mean()
axes[0].set_title(f"secondary high against primary high turn on · {step:.0f} ps steps · {len(a.even)} runs each",
                  loc="left", fontsize=10, color=INK2)
for name, colour, label in (("even", ORANGE, a.names[0]), ("calibrated", GREEN, a.names[1])):
    axes[0].plot(x / 1e3, err[name], "o-", color=colour, markersize=3, linewidth=1.2,
                 label="{}: {:+.0f} .. {:+.0f} ps, {} rms".format(label, err[name].min(), err[name].max(), stats[name]["3_rise"]["rms_ps"]))
    axes[1].plot((x[1:] + x[:-1]) / 2e3, np.diff(err[name] + x), "o-", color=colour, markersize=3, linewidth=1.2,
                 label="{}: {} .. {} ps".format(label, *stats[name]["phase_step_ps"]))
axes[0].axhline(0, color=INK2, linewidth=0.8)
axes[1].axhline(step, color=INK2, linewidth=1, linestyle=(0, (4, 3)), label="asked")
axes[0].set_ylabel("phase error (ps)")
axes[1].set_ylabel("step to the next phase (ps)")
axes[1].set_xlabel("phase set (ns)")
for ax in axes:
    legend(ax)
fig.tight_layout()
fig.savefig(a.out, facecolor=SURFACE, dpi=150)
if a.show:
    plt.show()
