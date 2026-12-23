#!/usr/bin/env python3
"""b as a PWM through the carry delay line, as measure.py's pwm sweeps found it:

    plot_pwm.py OUT.png SWEEP_DIR [SWEEP_DIR ...] [--show]

Three panels: the pulse width set and measured; the width's and each edge's error against the
setting (less their mean: the pin's fixed delay is not the PWM's); the step from code to code.
Sweeps of the same codes are averaged, and their disagreement printed as the noise. Statistics as
json.
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves it out
from plot_linearity import GREEN, GRID, INK, INK2, ORANGE, PINK, SURFACE, legend, panel, style  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("out"), ap.add_argument("sweeps", nargs="+")
ap.add_argument("--show", action="store_true")
a = ap.parse_args()
S = [json.load(open(os.path.join(d, "sweep.json"))) for d in a.sweeps]
P = S[0]["points"]
rise_set, fall_set = (np.array([p[k] for p in P]) * 1e3 for k in ("rise_set_ns", "fall_set_ns"))
width_set = fall_set - rise_set
rise = np.array([[p["b_rise"]["mean_ns"] for p in s["points"]] for s in S]) * 1e3
fall = np.array([[p["b_fall"]["mean_ns"] for p in s["points"]] for s in S]) * 1e3


def error(measured, target):
    e = measured - target
    return e - e.mean(axis=1, keepdims=True)


errors = {"width": error(fall - rise, width_set), "rise": error(rise, rise_set), "fall": error(fall, fall_set)}
mean = {k: v.mean(axis=0) for k, v in errors.items()}
steps = np.diff(mean["width"] + width_set)
asked = np.diff(width_set)
stats = {"points": len(P), "step_asked_ps": round(float(asked.mean()), 1), "taps_per_clock": S[0]["taps_per_clock"],
         "gain": round(float(np.polyfit(width_set, mean["width"] + width_set, 1)[0]), 5),
         "width_step_ps": [round(steps.min()), round(steps.max())], "steps_backwards": int((steps <= 0).sum())}
for k, v in mean.items():
    stats[k] = {"error_ps": [round(v.min()), round(v.max())], "rms_ps": round(float(v.std()), 1)}
    if len(S) > 1:
        stats[k]["noise_rms_ps"] = round(float((errors[k][1] - errors[k][0]).std() / 2), 1)
print(json.dumps(stats, indent=1))

import matplotlib  # noqa: E402
matplotlib.use("TkAgg" if a.show else "Agg")
import matplotlib.pyplot as plt  # noqa: E402

style(plt)
fig, axes = plt.subplots(3, 1, figsize=(8, 9), dpi=100, sharex=True, gridspec_kw={"height_ratios": [1.1, 1.2, 1]})
fig.patch.set_facecolor(SURFACE)
for ax in axes:
    panel(ax)
fig.suptitle("PWM through the carry delay line: pulse width", x=0.065, ha="left", fontsize=13, fontweight="bold", color=INK)
axes[0].set_title(f"{S[0]['build']['fast_khz'] / 1000:g} MHz clocks + delay line taps, {asked.mean():.0f} ps steps · "
                  f"ADP3450 folded, {len(S)} sweep{'s' if len(S) > 1 else ''}", loc="left", fontsize=10, color=INK2)
x = width_set / 1e3
axes[0].plot(x, x, color=INK2, linewidth=1, linestyle=(0, (4, 3)), label="set")
axes[0].plot(x, x + mean["width"] / 1e3, "o", color=GREEN, markersize=3.5, label="measured")
for k, colour, marker in (("rise", PINK, "o"), ("fall", ORANGE, "s"), ("width", GREEN, "o")):
    axes[1].plot(x, mean[k], marker + "-", color=colour, markersize=3, linewidth=1.4 if k == "width" else 0.8,
                 label=f"{k}: {mean[k].min():+.0f} .. {mean[k].max():+.0f} ps")
axes[1].axhline(0, color=INK2, linewidth=0.8)
axes[2].bar((x[1:] + x[:-1]) / 2, steps, width=0.75 * np.diff(x), color=GREEN)
axes[2].axhline(asked.mean(), color=INK2, linewidth=1, linestyle=(0, (4, 3)), label=f"asked: {asked.mean():.0f} ps")
axes[0].set_ylabel("width (ns)")
axes[1].set_ylabel("error against the setting (ps)")
axes[2].set_ylabel("step to the next width (ps)")
axes[2].set_xlabel("pulse width set (ns)")
for ax in axes:
    legend(ax)
fig.tight_layout()
fig.savefig(a.out, facecolor=SURFACE, dpi=150)
if a.show:
    plt.show()
