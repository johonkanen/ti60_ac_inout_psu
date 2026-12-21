#!/usr/bin/env python3
"""Linearity plots of channel a from measure.py's sweeps (sweep.json in a results folder).

    plot_linearity.py RESULTS_DIR [RESULTS_DIR ...] [--show]

A duty sweep (--what duty) gives the PWM's linearity: the pulse width, a's fall less its rise
(each timed against the reference's edge of the same direction, which stays still), against the
duty code, the ideal one fine step a code. Three panels: the width change with the ideal line, the
width's error from it (as measured, and after the best-fit gain: the INL), and each code's step
(DNL). A center sweep gives each edge's own linearity: INL and DNL of the rise and the fall.

Saved as linearity_width.png / linearity_edges.png in each results folder; --show also opens them
in windows. Run with the scope's venv: ~/waveforms_setup_for_claude/venv/bin/python -I ...
"""
import argparse
import json
import os
import sys

import numpy as np

SURFACE, INK, INK2, GRID = "#1a1a19", "#f0efec", "#c3c2b7", "#3a3a37"
GREEN, BLUE, ORANGE, PINK = "#22c55e", "#5c7cff", "#ff8c00", "#ff1493"


def style(plt):
    plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2})


def panel(ax):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def legend(ax, loc="best"):
    leg = ax.legend(loc=loc, fontsize=8, frameon=True, facecolor=SURFACE, edgecolor=GRID)
    for x in leg.get_texts():
        x.set_color(INK2)


def subtitle(r):
    b = r["build"]
    khz = b.get("fast_khz", 0)
    return (f"{khz / 1000:g} MHz fast clock, {r['step_ns'] * 1e3:g} ps steps (scheme A, DDIO) · "
            f"ADP3450, 100 MS/s folded, 8 captures a code")


def width_figure(plt, r):
    codes = np.array(r["codes"])
    step = r["step_ns"]
    rise = np.array([p["a_rise"]["mean_ns"] for p in r["points"]])
    fall = np.array([p["a_fall"]["mean_ns"] for p in r["points"]])
    sem = np.hypot([p["a_rise"]["sem_ns"] for p in r["points"]], [p["a_fall"]["sem_ns"] for p in r["points"]])
    width = fall - rise
    i0 = int(np.argmin(np.abs(codes)))
    dw = width - width[i0]                         # the width's change from code 0 (ns)
    ideal = (codes - codes[i0]) * step
    error_ps = (dw - ideal) * 1e3
    gain, offset = np.polyfit(codes, dw, 1)
    inl_ps = (dw - (offset + gain * codes)) * 1e3
    dnl_ps = (np.diff(dw) - step) * 1e3

    fig, axes = plt.subplots(3, 1, figsize=(8, 9), dpi=100, sharex=True,
                             gridspec_kw={"height_ratios": [1.3, 1, 1]})
    fig.patch.set_facecolor(SURFACE)
    for ax in axes:
        panel(ax)
    fig.suptitle("PWM linearity: pulse width against the duty code", x=0.065, ha="left",
                 fontsize=13, fontweight="bold", color=INK)
    axes[0].set_title(subtitle(r), loc="left", fontsize=10, color=INK2)

    ax = axes[0]
    ax.plot(codes, ideal, color=INK2, linewidth=1, linestyle=(0, (4, 3)), label=f"ideal, {step * 1e3:g} ps a code")
    ax.plot(codes, dw, "o", color=GREEN, markersize=4, label="measured")
    ax.set_ylabel("width change (ns)")
    legend(ax, "upper left")

    ax = axes[1]
    ax.axhline(0, color=INK2, linewidth=0.8)
    ax.errorbar(codes, error_ps, yerr=sem * 1e3, fmt="o", color=GREEN, markersize=3.5, linewidth=1,
                label=f"against ideal (gain {gain / step:.4f})")
    ax.plot(codes, inl_ps, "-", color=ORANGE, linewidth=1, label=f"INL, after the gain: "
            f"{inl_ps.min():+.0f} .. {inl_ps.max():+.0f} ps")
    ax.set_ylabel(f"width error (ps; a step is {step * 1e3:g})")
    lim = max(50.0, 1.4 * float(max(np.max(np.abs(error_ps) + sem * 1e3), np.max(np.abs(inl_ps)))))
    ax.set_ylim(-lim, lim)
    legend(ax, "lower left")

    ax = axes[2]
    ax.axhline(0, color=INK2, linewidth=0.8)
    ax.bar(codes[:-1] + 0.5, dnl_ps, width=0.7, color=GREEN)
    ax.set_ylabel("DNL: step - ideal (ps)")
    ax.set_xlabel("duty code (fine steps from the default 25 %)")
    ax.set_title(f"each code's step: {np.diff(dw).min() * 1e3:.0f} .. {np.diff(dw).max() * 1e3:.0f} ps "
                 f"for {step * 1e3:g} (DNL {dnl_ps.min() / (step * 1e3):+.3f} .. {dnl_ps.max() / (step * 1e3):+.3f} "
                 f"steps)", loc="left", fontsize=9, color=INK2)
    fig.tight_layout()
    stats = {"gain": gain / step, "inl_ps": [float(inl_ps.min()), float(inl_ps.max())],
             "error_ps": [float(error_ps.min()), float(error_ps.max())],
             "dnl_ps": [float(dnl_ps.min()), float(dnl_ps.max())], "codes": [int(codes[0]), int(codes[-1])]}
    return fig, stats


def edges_figure(plt, r):
    codes = np.array(r["codes"])
    step = r["step_ns"]
    fig, axes = plt.subplots(2, 1, figsize=(8, 6.5), dpi=100, sharex=True)
    fig.patch.set_facecolor(SURFACE)
    for ax in axes:
        panel(ax)
    fig.suptitle("Edge linearity: each edge against the center code", x=0.065, ha="left",
                 fontsize=13, fontweight="bold", color=INK)
    axes[0].set_title(subtitle(r), loc="left", fontsize=10, color=INK2)
    stats = {}
    for edge, colour, marker in (("rise", GREEN, "o"), ("fall", PINK, "s")):
        e = r[edge]
        m = np.array(e["mean_ns"])
        sem = np.array(e["sem_ns"]) * 1e3
        x = np.array(e["ideal_steps"])
        slope, offset = np.polyfit(x, m, 1)
        inl = (m - (offset + slope * x)) * 1e3
        dnl = (np.diff(m) - slope * np.diff(x)) * 1e3
        axes[0].errorbar(codes, inl, yerr=sem, fmt=marker + "-", color=colour, markersize=3.5, linewidth=1,
                         label=f"{edge}: step {slope * 1e3:.1f} ps, INL {inl.min():+.0f} .. {inl.max():+.0f} ps")
        axes[1].plot(codes[:-1] + 0.5, dnl, marker + "-", color=colour, markersize=3.5, linewidth=1,
                     label=f"{edge}: DNL {dnl.min():+.0f} .. {dnl.max():+.0f} ps")
        stats[edge] = {"step_ps": slope * 1e3, "inl_ps": [float(inl.min()), float(inl.max())],
                       "dnl_ps": [float(dnl.min()), float(dnl.max())]}
    for ax in axes:
        ax.axhline(0, color=INK2, linewidth=0.8)
        legend(ax, "lower left")
    axes[0].set_ylabel("INL: position - fit (ps)")
    axes[1].set_ylabel("DNL: step - fit step (ps)")
    axes[1].set_xlabel("center code (fine steps from the default)")
    fig.tight_layout()
    return fig, stats


def tap_figure(plt, r, model=None):
    """b's pin through the carry delay line: each tap's delay (rise, fall) against tap 0's, the
    timing model's beside it (shifted to the same mean), the taps sorted by delay (the line used
    through a calibration table) and the gaps along that sorted curve."""
    codes = np.array(r["codes"])
    rise = np.array([p["b_rise"]["mean_ns"] for p in r["points"]]) * 1e3
    fall = np.array([p["b_fall"]["mean_ns"] for p in r["points"]]) * 1e3
    rsem = np.array([p["b_rise"]["sem_ns"] for p in r["points"]]) * 1e3
    rel = rise - rise.min()
    fig, axes = plt.subplots(3, 1, figsize=(8, 9.5), dpi=100, gridspec_kw={"height_ratios": [1.3, 1, 0.8]})
    fig.patch.set_facecolor(SURFACE)
    for ax in axes:
        panel(ax)
    fig.suptitle("Carry delay line: each tap's delay at b's pin", x=0.065, ha="left", fontsize=13,
                 fontweight="bold", color=INK)
    axes[0].set_title(f"96 EFX_ADD taps, hand placed and locked (.placeloc + .rcf) · "
                      f"{r['build'].get('fast_khz', 0) / 1000:g} MHz coarse edge · ADP3450 folded",
                      loc="left", fontsize=10, color=INK2)
    ax = axes[0]
    ax.errorbar(codes, rel, yerr=rsem, fmt="o", color=PINK, markersize=3, linewidth=1, label="rise, measured")
    ax.plot(codes, fall - rise.min() - (fall.mean() - rise.mean()), "s", color=ORANGE, markersize=2.5,
            markerfacecolor="none", label="fall, measured (shifted to the rise's mean)")
    stats = {"span_ps": float(np.ptp(rise)), "rise_fall_mean_ps": float(fall.mean() - rise.mean())}
    if model is not None:
        mt = {t["tap"]: t for t in model["taps"]}
        for key, colour, label in (("max_ps", BLUE, "model, slow corner"), ("min_ps", GREEN, "model, fast corner")):
            m = np.array([mt[c][key] for c in codes], dtype=float)
            ax.plot(codes, m - m.mean() + rel.mean(), "-", color=colour, linewidth=1, label=label)
            stats[f"model_{key}_span"] = float(np.ptp(m))
        mm = np.array([mt[c]["max_ps"] for c in codes], dtype=float)
        stats["corr_with_model"] = float(np.corrcoef(mm, rise)[0, 1])
    ax.set_ylabel("delay from the earliest tap (ps)")
    ax.set_xlabel("tap")
    legend(ax, "upper left")

    ax = axes[1]
    order = np.argsort(rise)
    srt = rel[order]
    ax.plot(np.arange(len(srt)), srt, "o-", color=PINK, markersize=3, linewidth=1)
    ax.set_xlabel("taps sorted by measured delay")
    ax.set_ylabel("delay (ps)")
    ax.set_title(f"the line through a calibration table: {len(srt)} delays over {np.ptp(srt):.0f} ps",
                 loc="left", fontsize=9, color=INK2)

    ax = axes[2]
    gaps = np.diff(srt)
    ax.bar(np.arange(len(gaps)) + 0.5, gaps, width=0.8, color=PINK)
    ax.axhline(100, color=INK2, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(0, 102, " 100 ps target", color=INK2, fontsize=8, va="bottom")
    ax.set_xlabel("between sorted taps")
    ax.set_ylabel("gap (ps)")
    ax.set_title(f"gaps: mean {gaps.mean():.1f} ps, largest {gaps.max():.0f} ps, "
                 f"{int((gaps > 100).sum())} over 100 ps", loc="left", fontsize=9, color=INK2)
    stats.update({"gap_mean_ps": float(gaps.mean()), "gap_max_ps": float(gaps.max()),
                  "gaps_over_100": int((gaps > 100).sum())})
    fig.tight_layout()
    return fig, stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--model", help="tap sweep: check_line.py's json of the same build, drawn beside")
    args = ap.parse_args()
    import matplotlib
    matplotlib.use("TkAgg" if args.show else "Agg")
    import matplotlib.pyplot as plt
    style(plt)
    for d in args.dirs:
        with open(os.path.join(d, "sweep.json")) as f:
            r = json.load(f)
        if r["what"] == "tap":
            model = None
            if args.model:
                with open(args.model) as f:
                    model = json.load(f)
            fig, stats = tap_figure(plt, r, model)
            out = os.path.join(d, "line_taps.png")
        elif r["what"] == "duty":
            fig, stats = width_figure(plt, r)
            out = os.path.join(d, "linearity_width.png")
        else:
            fig, stats = edges_figure(plt, r)
            out = os.path.join(d, "linearity_edges.png")
        fig.savefig(out, facecolor=SURFACE, dpi=150)
        print(out)
        print(json.dumps(stats, indent=1))
    if args.show:
        plt.show()


if __name__ == "__main__":
    sys.exit(main())
