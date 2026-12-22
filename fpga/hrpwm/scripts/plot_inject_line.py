#!/usr/bin/env python3
"""The injection delay line as measured: one or more passes of measure.py's tap sweep against the
timing model (check_inject_line.py's json).

    plot_inject_line.py OUT.png MODEL.json PASS_DIR [PASS_DIR ...] [--clock-ps 1250] [--show]

Three panels: every tap's delay from tap 0 (rise, fall, the model's two corners); each tap's
distance from the straight line through all of them (INL); the step from tap to tap. The
passes are averaged, weighted alike; their disagreement is the measurement's own noise and is
printed beside the steps', so that an uneven step is not claimed from noise. Prints the
statistics, the largest gap folded on the coarse clock included, as json.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves it out
from plot_linearity import BLUE, GREEN, GRID, INK, INK2, ORANGE, PINK, SURFACE, legend, panel, style

ap = argparse.ArgumentParser()
ap.add_argument("out"), ap.add_argument("model"), ap.add_argument("passes", nargs="+")
ap.add_argument("--clock-ps", type=float, default=1250)
ap.add_argument("--show", action="store_true")
a = ap.parse_args()

sweeps = [json.load(open(os.path.join(d, "sweep.json"))) for d in a.passes]
codes = np.array(sweeps[0]["codes"])
data = {e: np.array([[p[f"b_{e}"]["mean_ns"] * 1e3 for p in s["points"]] for s in sweeps]) for e in ("rise", "fall")}
model = {t["tap"]: t for t in json.load(open(a.model))["taps"]}
stats = {}


def line(y):
    slope, offset = np.polyfit(codes, y, 1)
    return slope, offset, y - (offset + slope * codes)


mean = {e: d.mean(axis=0) for e, d in data.items()}
both = (mean["rise"] - mean["rise"].mean() + mean["fall"] - mean["fall"].mean()) / 2
for e, y in [*mean.items(), ("both", both)]:
    slope, _, inl = line(y)
    s = np.diff(y)
    fold = np.sort(np.mod(y - y[0], a.clock_ps))
    gaps = np.diff(np.append(fold, fold[0] + a.clock_ps))
    stats[e] = {"ps_per_tap": round(slope, 2), "span_ps": round(y[-1] - y[0]), "inl_ps": [round(inl.min()), round(inl.max())],
                "step_ps": [round(s.min()), round(s.max())], "step_std_ps": round(s.std(), 1),
                "steps_backwards": int((s <= 0).sum()), "largest_gap_folded_ps": round(gaps.max())}
    if e != "both" and len(sweeps) > 1:
        r = data[e] - data[e].mean(axis=1, keepdims=True)
        noise = (r[1] - r[0]).std() / 2          # of the two passes' mean, one tap
        stats[e]["noise_one_tap_ps"] = round(noise, 1)
        stats[e]["noise_one_step_ps"] = round(noise * np.sqrt(2), 1)
        stats[e]["passes_inl_correlation"] = round(float(np.corrcoef(line(data[e][0])[2], line(data[e][1])[2])[0, 1]), 2)
stats["rise_fall_inl_correlation"] = round(float(np.corrcoef(line(mean["rise"])[2], line(mean["fall"])[2])[0, 1]), 2)
print(json.dumps(stats, indent=1))

import matplotlib  # noqa: E402
matplotlib.use("TkAgg" if a.show else "Agg")
import matplotlib.pyplot as plt  # noqa: E402

style(plt)
fig, axes = plt.subplots(3, 1, figsize=(8, 9), dpi=100, sharex=True, gridspec_kw={"height_ratios": [1.3, 1, 1]})
fig.patch.set_facecolor(SURFACE)
for ax in axes:
    panel(ax)
fig.suptitle("Delay line without a tree: each tap's delay at b's pin", x=0.065, ha="left", fontsize=13,
             fontweight="bold", color=INK)
axes[0].set_title(f"{len(codes)} taps, {sweeps[0]['build']['fast_khz'] / 1000:g} MHz launch clock · ADP3450 folded, "
                  f"{len(sweeps)} passes averaged", loc="left", fontsize=10, color=INK2)
for key, colour, label in (("max_ps", BLUE, "model, slow corner"), ("min_ps", GREEN, "model, fast corner")):
    m = np.array([model[c][key] for c in codes], dtype=float)
    axes[0].plot(codes, m - m[0], color=colour, linewidth=1, label=label)
for e, colour, marker in (("rise", PINK, "o"), ("fall", ORANGE, "s")):
    slope, offset, inl = line(mean[e])
    axes[0].plot(codes, mean[e] - offset, marker, color=colour, markersize=3, markerfacecolor="none" if e == "fall" else colour,
                 label=f"{e}, measured: {slope:.1f} ps a tap")
    axes[1].plot(codes, inl, marker + "-", color=colour, markersize=3, linewidth=1, label=f"{e}: {inl.min():+.0f} .. {inl.max():+.0f} ps")
    axes[2].plot(codes[:-1] + 0.5, np.diff(mean[e]), marker + "-", color=colour, markersize=3, linewidth=1, label=e)
axes[1].axhline(0, color=INK2, linewidth=0.8)
axes[2].axhline(0, color=INK2, linewidth=0.8)
axes[2].axhline(100, color=INK2, linewidth=1, linestyle=(0, (4, 3)), label="100 ps target")
axes[0].set_ylabel("delay (ps)")
axes[1].set_ylabel("distance from a straight line (ps)")
axes[2].set_ylabel("step to the next tap (ps)")
axes[2].set_xlabel("tap")
for ax in axes:
    legend(ax)
fig.tight_layout()
fig.savefig(a.out, facecolor=SURFACE, dpi=150)
if a.show:
    plt.show()
