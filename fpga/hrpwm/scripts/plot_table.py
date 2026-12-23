#!/usr/bin/env python3
"""What the tap table does for b's PWM: measure.py's pwm sweeps by the taps per clock and by the
table (tap_table.py), the same widths, runs taken in turn.

    plot_table.py OUT.png --factor DIR [DIR ...] --table DIR [DIR ...] [--show]

Two panels, the width's error and the step from width to width, both ways. The statistics (json)
give each edge too, and rms errors with the noise taken off: the runs of one kind disagree by
noise alone, so noise and error can be told apart.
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
ap.add_argument("--factor", nargs="+", required=True)
ap.add_argument("--table", nargs="+", required=True)
ap.add_argument("--show", action="store_true")
a = ap.parse_args()


def load(dirs):
    S = [json.load(open(os.path.join(d, "sweep.json"))) for d in dirs]
    P = S[0]["points"]
    out = {}
    for e in ("rise", "fall"):
        target = np.array([p[f"{e}_set_ns"] for p in P]) * 1e3
        out[e] = np.array([[p[f"b_{e}"]["mean_ns"] * 1e3 for p in s["points"]] for s in S]) - target
    out["width"] = out["fall"] - out["rise"]
    out = {k: v - v.mean(axis=1, keepdims=True) for k, v in out.items()}
    return np.array([p["fall_set_ns"] - p["rise_set_ns"] for p in P]), out


stats, runs = {}, {}
for name, dirs in (("factor", a.factor), ("table", a.table)):
    x, runs[name] = load(dirs)
    stats[name] = {}
    for k, v in runs[name].items():
        m, n = v.mean(axis=0), len(v)
        noise = np.sqrt(v.var(axis=0, ddof=1).mean() / n) if n > 1 else float("nan")    # of the mean
        stats[name][k] = {"error_ps": [round(m.min()), round(m.max())], "rms_ps": round(float(m.std()), 1),
                          "noise_rms_ps": round(float(noise), 1),
                          "rms_less_noise_ps": round(float(np.sqrt(max(0.0, m.var() - noise ** 2))), 1)}
    s = np.diff(runs[name]["width"].mean(axis=0) + x * 1e3)
    stats[name]["width_step_ps"] = [round(s.min()), round(s.max())]
    stats[name]["steps_backwards"] = int((s <= 0).sum())
print(json.dumps(stats, indent=1))

import matplotlib  # noqa: E402
matplotlib.use("TkAgg" if a.show else "Agg")
import matplotlib.pyplot as plt  # noqa: E402

style(plt)
fig, axes = plt.subplots(2, 1, figsize=(8, 7), dpi=100, sharex=True)
fig.patch.set_facecolor(SURFACE)
for ax in axes:
    panel(ax)
fig.suptitle("PWM pulse width: one calibration number or a table of taps", x=0.065, ha="left", fontsize=13,
             fontweight="bold", color=INK)
axes[0].set_title(f"{np.diff(x).mean() * 1e3:.0f} ps steps · ADP3450 folded, {len(a.table)} runs each, taken in turn",
                  loc="left", fontsize=10, color=INK2)
for name, colour, label in (("factor", ORANGE, "taps per clock"), ("table", GREEN, "table")):
    m = runs[name]["width"].mean(axis=0)
    w = stats[name]["width"]
    axes[0].plot(x, m, "o-", color=colour, markersize=3, linewidth=1.2,
                 label=f"{label}: {m.min():+.0f} .. {m.max():+.0f} ps, {w['rms_ps']} rms")
    axes[1].plot((x[1:] + x[:-1]) / 2, np.diff(m + x * 1e3), "o-", color=colour, markersize=3, linewidth=1.2,
                 label="{}: {} .. {} ps".format(label, *stats[name]["width_step_ps"]))
axes[0].axhline(0, color=INK2, linewidth=0.8)
axes[1].axhline(np.diff(x).mean() * 1e3, color=INK2, linewidth=1, linestyle=(0, (4, 3)), label="asked")
axes[0].set_ylabel("width error (ps)")
axes[1].set_ylabel("step to the next width (ps)")
axes[1].set_xlabel("pulse width set (ns)")
for ax in axes:
    legend(ax)
fig.tight_layout()
fig.savefig(a.out, facecolor=SURFACE, dpi=150)
if a.show:
    plt.show()
