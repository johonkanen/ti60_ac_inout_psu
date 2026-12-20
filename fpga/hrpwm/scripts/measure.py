#!/usr/bin/env python3
"""High-resolution PWM measurements with the ADP3450 (docs/hrpwm_plan.md, "Measuring with the scope").

The FPGA's hrpwm_harness (fpga/source/hrpwm/hrpwm_harness.vhd) is set through the board's /reg
(firmware/apps/scope/src/hrpwm_regs.c); the scope keeps the device open and takes free-running
captures of all four probes at 100 MS/s:

    CH1 trigger (GPIOR_24)   CH2 reference (GPIOR_N_13)   CH3 channel a (GPIOR_P_16)   CH4 channel b (GPIOR_P_18)

The edges are far faster than the 10 ns sample period, so an edge time interpolated between two
samples says mostly where the samples fell (errors of several ns, bimodal, not averaging out cleanly:
2026-12-20). Instead each capture is folded: the harness's outputs repeat every period exactly, the
period (626 clocks, 5.008 us) is not a whole number of samples, so the samples of thousands of periods
fall at every phase of it. The period and phase come from a straight-line fit to the reference's
rising edges; every sample of every channel is placed by its phase in the period and averaged into
25 ps bins, an equivalent-time waveform of each channel. Its edges are the mid-level crossings of
those waveforms, and a's and b's are timed against the reference's (the nearest edge of the same
direction). All four channels are sampled together, so the scope's timebase drops out. One value per
capture and edge; the spread over captures is the measurement's own noise.

    measure.py info                         the harness's registers
    measure.py edges [--isolated]           a and b against the reference at the current settings
                                            (or with ISOLATED's edges apart)
    measure.py calibrate [--captures N]     phase 0: the channels' skew with every edge equal, the known
                                            shifts of whole and half clocks, repeatability
    measure.py sweep --ch a --codes -4:5    a's two edges moved together by each code (half clocks)
    measure.py waves [--shift N]            the folded waveforms around the reference's edges, a's
                                            edges shifted by N half clocks

Run with the scope's venv: ~/waveforms_setup_for_claude/venv/bin/python -I measure.py ...
Results (.npz, .json, .png) go to --out (default fpga/hrpwm/results/<date>_<command>).
"""
import argparse
import json
import os
import sys
import time
import urllib.request
from ctypes import byref, c_double, c_int, c_ubyte, cdll, create_string_buffer

import numpy as np

BOARD = "192.168.20.11"
BASE = 1400
REG = {"period": 0, "ref_rise": 1, "ref_fall": 2, "a_rise": 3, "a_fall": 4, "b_rise": 5, "b_fall": 6,
       "trigger": 7, "build": 8, "periods": 9}
CLOCK_HZ = 125e6
HALF_NS = 0.5e9 / CLOCK_HZ          # one half clock step, 4 ns
DEFAULTS = {"period": 626, "ref_rise": 200, "ref_fall": 826, "a_rise": 200, "a_fall": 826,
            "b_rise": 200, "b_fall": 826, "trigger": 16}
CHANNELS = {1: "trigger", 2: "ref", 3: "a", 4: "b"}
# every channel's edges 200 half clocks (800 ns) from the others': an edge near another channel's
# switches is moved by its crosstalk and ringing (up to 0.75 ns on the board with the probes'
# ground leads, 2026-12-20), so known shifts are measured this way
ISOLATED = {"period": 626, "ref_rise": 200, "ref_fall": 826, "a_rise": 400, "a_fall": 1026,
            "b_rise": 600, "b_fall": 1226, "trigger": 16}


# --- the board's registers -------------------------------------------------------------------------

def reg_read(name, n=1, board=BOARD):
    with urllib.request.urlopen(f"http://{board}/reg?a={BASE + REG[name]}&n={n}", timeout=5) as r:
        return json.load(r)["v"]


def reg_write(settings, board=BOARD):
    """Writes {name: value}; returns once a whole period has run with them (the harness takes
    settings at a period start)."""
    for name, value in settings.items():
        req = urllib.request.Request(f"http://{board}/reg?a={BASE + REG[name]}&w={int(value)}",
                                     method="POST", data=b"")
        with urllib.request.urlopen(req, timeout=5) as r:
            got = json.load(r)["v"][0]
        if got != int(value) & 0xffffffff:
            sys.exit(f"{name}: wrote {value}, reads {got}")
    time.sleep(0.002)


def harness_present(board=BOARD):
    build = reg_read("build", board=board)[0]
    if build >> 16 != 0x4850:
        sys.exit(f"no HRPWM harness in the FPGA image (build register {build:#x}): load a harness image")
    return {"outdelay_a": (build >> 8) & 0xff, "outdelay_b": build & 0xff}


# --- the scope ---------------------------------------------------------------------------------------

class Scope:
    """The ADP3450's four analog inputs, free running at fs; kept open across captures."""

    def __init__(self, fs=100e6, samples=2 ** 21, attenuation=10.0, volts_range=10.0, offset=1.65):
        self.dwf = cdll.LoadLibrary("libdwf.so")
        self.h = c_int()
        self.dwf.FDwfDeviceConfigOpen(c_int(-1), c_int(0), byref(self.h))
        if self.h.value == 0:
            err = create_string_buffer(512)
            self.dwf.FDwfGetLastErrorMsg(err)
            sys.exit("scope open failed (the WaveForms GUI must be closed): " + err.value.decode().strip())
        d, h = self.dwf, self.h
        d.FDwfAnalogInFrequencySet(h, c_double(fs))
        got = c_double()
        d.FDwfAnalogInFrequencyGet(h, byref(got))
        self.fs = got.value
        biggest = c_int()
        d.FDwfAnalogInBufferSizeInfo(h, None, byref(biggest))
        self.n = min(samples, biggest.value)
        d.FDwfAnalogInBufferSizeSet(h, c_int(self.n))
        self.ranges = {}
        for ch in CHANNELS:
            c = c_int(ch - 1)
            d.FDwfAnalogInChannelEnableSet(h, c, c_int(1))
            d.FDwfAnalogInChannelAttenuationSet(h, c, c_double(attenuation))
            d.FDwfAnalogInChannelRangeSet(h, c, c_double(volts_range))
            d.FDwfAnalogInChannelOffsetSet(h, c, c_double(offset))
            r = c_double()
            d.FDwfAnalogInChannelRangeGet(h, c, byref(r))
            self.ranges[ch] = r.value
        d.FDwfAnalogInTriggerSourceSet(h, c_ubyte(0))     # free run
        d.FDwfAnalogInConfigure(h, c_int(1), c_int(0))
        time.sleep(2)                                      # the input relays settle
        self.attenuation = attenuation
        self.capture()                                     # the first one after opening is bad

    def capture(self):
        d, h = self.dwf, self.h
        d.FDwfAnalogInConfigure(h, c_int(0), c_int(1))
        sts = c_ubyte()
        t0 = time.time()
        while True:
            d.FDwfAnalogInStatus(h, c_int(1), byref(sts))
            if sts.value == 2:
                break
            if time.time() - t0 > self.n / self.fs + 10:
                sys.exit("the capture did not finish")
            time.sleep(0.005)
        data = {}
        for ch in CHANNELS:
            buf = (c_double * self.n)()
            d.FDwfAnalogInStatusData(h, c_int(ch - 1), buf, c_int(self.n))
            data[ch] = np.frombuffer(buf, dtype=np.float64).copy()
        return data

    def close(self):
        self.dwf.FDwfDeviceCloseAll()


# --- edges -------------------------------------------------------------------------------------------

def crossings(v, fs):
    """Rising and falling crossings of the mid level, in seconds, linearly interpolated, with the
    channel's low and high levels."""
    lo, hi = np.percentile(v, [0.5, 99.5])
    if hi - lo < 0.5:
        return np.array([]), np.array([]), lo, hi
    mid = 0.5 * (lo + hi)
    above = v > mid
    idx = np.nonzero(above[1:] != above[:-1])[0]          # crossing between idx and idx + 1
    frac = (mid - v[idx]) / (v[idx + 1] - v[idx])
    t = (idx + frac) / fs
    rising = above[idx + 1]
    return t[rising], t[~rising], lo, hi


BIN_S = 25e-12
SMOOTH = 4


def fold(data, fs):
    """Equivalent-time waveforms of every channel over one period, from one capture: the period
    fitted to the reference's rising edges, its rising edge at a quarter period and its falling
    edge (a half period high in the harness's defaults) near three quarters, away from the wrap.
    Returns the bins' times (s), {ch: mean volts per bin}, the period (s)."""
    rr = crossings(data[2], fs)[0]
    if len(rr) < 10:
        sys.exit("no reference edges on CH2: is the harness image loaded and the probe on?")
    p0 = np.median(np.diff(rr))
    # each edge's period number counted edge to edge (from the whole span it drifts off by one)
    k = np.concatenate(([0], np.cumsum(np.round(np.diff(rr) / p0))))
    period, t0 = np.polyfit(k, rr, 1)
    # refined on the folded reference itself: the rising edge of each sixteenth of the capture,
    # folded with the period so far, drifts by the period's error times its periods
    for _ in range(3):
        period, t0 = refine(data[2], fs, period, t0)
    n = len(data[2])
    phase = (np.arange(n) / fs - t0 + period / 4) % period
    nb = int(period / BIN_S)
    idx = np.minimum((phase / period * nb).astype(np.int64), nb - 1)
    counts = np.bincount(idx, minlength=nb)
    tb = (np.arange(nb) + 0.5) * period / nb
    waves = {}
    for ch, v in data.items():
        w = np.bincount(idx, weights=v, minlength=nb) / np.maximum(counts, 1)
        empty = counts == 0
        if empty.any():
            w[empty] = np.interp(tb[empty], tb[~empty], w[~empty])
        waves[ch] = w
    return tb, waves, period


def refine(v, fs, period, t0, chunks=16, bin_s=100e-12):
    """The period and phase corrected from the reference's rising edge in each of chunks parts of
    the capture, each folded on its own: a straight line through the edge's positions."""
    n = len(v)
    nb = int(period / bin_s)
    centres, positions = [], []
    for c in range(chunks):
        i0, i1 = c * n // chunks, (c + 1) * n // chunks
        t = np.arange(i0, i1) / fs
        phase = (t - t0 + period / 4) % period
        idx = np.minimum((phase / period * nb).astype(np.int64), nb - 1)
        counts = np.bincount(idx, minlength=nb)
        w = np.bincount(idx, weights=v[i0:i1], minlength=nb) / np.maximum(counts, 1)
        ok = counts > 0
        tb = (np.arange(nb) + 0.5) * period / nb
        w = np.interp(tb, tb[ok], w[ok])
        r = folded_edges(tb, w)[0]
        if r is None:
            return period, t0
        centres.append((0.5 * (i0 + i1) / fs - t0) / period)      # in periods
        positions.append(r - period / 4)                           # the edge's offset from t0
    slope, offset = np.polyfit(centres, positions, 1)
    return period + slope, t0 + offset


def folded_edges(tb, w):
    """The mid-level crossings of a folded waveform: (rising times, falling times, low, high);
    a direction with several crossings keeps its steepest."""
    lo, hi = np.percentile(w, [0.5, 99.5])
    if hi - lo < 0.5:
        return None, None, lo, hi
    w = np.convolve(w, np.ones(SMOOTH) / SMOOTH, mode="same")    # SMOOTH bins: 100 ps at 25 ps
    mid = 0.5 * (lo + hi)
    above = w > mid
    i = np.nonzero(above[1:] != above[:-1])[0]
    t = tb[i] + (mid - w[i]) / (w[i + 1] - w[i]) * (tb[1] - tb[0])
    span = max(2, int(1e-9 / (tb[1] - tb[0])))                    # the slope over +-1 ns
    slope = np.abs(w[np.minimum(i + span, len(w) - 1)] - w[np.maximum(i - span, 0)])
    rising = above[i + 1]
    pick = lambda m: t[m][np.argmax(slope[m])] if m.any() else None
    return pick(rising), pick(~rising), lo, hi


def measure(scope, captures, keep_waves=False):
    """Delays of a's and b's edges after the reference's, one value per capture:
    {"a_rise": array (s), ...}, the mean period, the levels, and the last capture's folded
    waveforms if asked."""
    out = {k: [] for k in ("a_rise", "a_fall", "b_rise", "b_fall")}
    periods, levels, last = [], {}, None
    for _ in range(captures):
        data = scope.capture()
        tb, waves, period = fold(data, scope.fs)
        periods.append(period)
        e = {ch: folded_edges(tb, w) for ch, w in waves.items()}
        ref_r, ref_f = e[2][0], e[2][1]
        if ref_r is None or ref_f is None or abs(ref_r - period / 4) > 2e-9:
            print(f"  a capture did not fold (reference edge at {ref_r}): left out", flush=True)
            ref_r = ref_f = np.nan
        wrap = lambda d: ((d + period / 2) % period) - period / 2
        for ch, name in ((3, "a"), (4, "b")):
            r, f = e[ch][0], e[ch][1]
            out[name + "_rise"].append(wrap(r - ref_r) if r is not None else np.nan)
            out[name + "_fall"].append(wrap(f - ref_f) if f is not None else np.nan)
            if r is None or f is None:
                print(f"  CH{ch}: no edge in the folded waveform", flush=True)
        for ch in CHANNELS:
            levels.setdefault(ch, []).append(e[ch][2:])
        if keep_waves:
            last = (tb, waves)
    out = {k: np.array(v) for k, v in out.items()}
    lv = {ch: np.mean(v, axis=0).tolist() for ch, v in levels.items()}
    return (out, float(np.mean(periods)), lv, last) if keep_waves else (out, float(np.mean(periods)), lv)


def summary(d):
    """Mean over the captures, their standard deviation and the mean's standard error, count (ns)."""
    d = d[np.isfinite(d)]
    if len(d) == 0:
        return {"mean_ns": float("nan"), "std_ns": float("nan"), "sem_ns": float("nan"), "n": 0}
    sd = float(np.std(d, ddof=1)) if len(d) > 1 else float("nan")
    return {"mean_ns": float(np.mean(d) * 1e9), "std_ns": sd * 1e9,
            "sem_ns": sd / np.sqrt(len(d)) * 1e9, "n": int(len(d))}


def print_summary(label, s):
    print(f"  {label:8s} {s['mean_ns']:10.4f} ns  capture std {s['std_ns'] * 1e3:6.1f} ps  "
          f"mean +- {s['sem_ns'] * 1e3:5.1f} ps  ({s['n']} captures)")


# --- plots in the scope skill's style -----------------------------------------------------------------

SURFACE, INK, INK2, GRID = "#1a1a19", "#f0efec", "#c3c2b7", "#3a3a37"
COL = {"ref": "#5c7cff", "a": "#22c55e", "b": "#ff1493", "trigger": "#ff8c00"}


def styled(title, subtitle):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2})
    fig, ax = plt.subplots(figsize=(8, 4), dpi=100)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    fig.suptitle(title, x=0.065, ha="left", fontsize=13, fontweight="bold", color=INK)
    ax.set_title(subtitle, loc="left", fontsize=10, color=INK2)
    return plt, fig, ax


def legend(ax):
    leg = ax.legend(loc="best", fontsize=8, frameon=True, facecolor=SURFACE, edgecolor=GRID)
    for x in leg.get_texts():
        x.set_color(INK2)


# --- commands ----------------------------------------------------------------------------------------

def out_dir(args, command):
    d = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results",
                                 time.strftime("%Y-%m-%d_%H%M%S_") + command)
    os.makedirs(d, exist_ok=True)
    return os.path.abspath(d)


def save(d, name, result, arrays):
    with open(os.path.join(d, name + ".json"), "w") as f:
        json.dump(result, f, indent=1)
    np.savez(os.path.join(d, name + ".npz"), **arrays)


def cmd_info(args):
    names = list(REG)
    values = reg_read(names[0], len(names), board=args.board)
    for name, v in zip(names, values):
        print(f"  {BASE + REG[name]}  {name:9s} {v:#x}" if name == "build" else f"  {BASE + REG[name]}  {name:9s} {v}")


def cmd_edges(args):
    build = harness_present(args.board)
    if args.isolated:
        reg_write(ISOLATED, args.board)
    scope = Scope(samples=args.samples)
    try:
        d, period, levels = measure(scope, args.captures)
    finally:
        scope.close()
    print(f"period {period * 1e9:.3f} ns, {scope.fs / 1e6:g} MS/s, x{scope.attenuation:g} probes, "
          f"build {build}")
    for ch, (lo, hi) in levels.items():
        print(f"  CH{ch} {CHANNELS[ch]:8s} {lo:+.2f} .. {hi:+.2f} V")
    for k, v in d.items():
        print_summary(k, summary(v))


def run_point(scope, settings, captures, board):
    reg_write(settings, board)
    d, period, levels = measure(scope, captures)
    return {k: summary(v) for k, v in d.items()}, d, period, levels


def cmd_calibrate(args):
    """Phase 0: every edge equal (the channels' skew, with their coupling), then with the channels'
    edges apart (ISOLATED) a's edges shifted by known whole and half clocks (b fixed: the reference's
    stability), each point measured twice in alternating order (repeatability)."""
    build = harness_present(args.board)
    d = out_dir(args, "calibrate")
    shifts = [0, 1, 2, -1, 0, 4, -2, 0]           # half clocks, 4 ns each; 0 three times
    scope = Scope(samples=args.samples)
    points = []
    arrays = {}
    try:
        together, _, _, _ = run_point(scope, DEFAULTS, args.captures, args.board)
        print("every edge equal (the defaults):")
        for k in ("a_rise", "a_fall", "b_rise", "b_fall"):
            print_summary(k, together[k])
        for rep in range(2):
            for s in shifts:
                settings = dict(ISOLATED)
                settings["a_rise"] = ISOLATED["a_rise"] + s
                settings["a_fall"] = ISOLATED["a_fall"] + s
                summ, raw, period, levels = run_point(scope, settings, args.captures, args.board)
                points.append({"repeat": rep, "shift_half": s, "period_ns": period * 1e9, "levels": levels,
                               **summ})
                for k, v in raw.items():
                    arrays[f"r{rep}_s{s}_{k}_{len(points)}"] = v
                print(f"repeat {rep}, a shifted {s:+d} half clocks ({s * HALF_NS:+.0f} ns):")
                for k in ("a_rise", "a_fall", "b_rise", "b_fall"):
                    print_summary(k, summ[k])
    finally:
        reg_write(DEFAULTS, args.board)
        scope.close()

    # the shift read back: a's delay minus its delay at shift 0 (the mean of the zero points of the
    # same repeat), against the shift asked for
    result = {"build": build, "fs": scope.fs, "attenuation": scope.attenuation, "samples": scope.n,
              "captures_per_point": args.captures, "together": together, "isolated": ISOLATED,
              "points": points, "readback": []}
    print("\nknown shifts read back (a's edges, against shift 0 of the same repeat):")
    for rep in range(2):
        zero = [p for p in points if p["repeat"] == rep and p["shift_half"] == 0]
        for edge in ("a_rise", "a_fall"):
            z = np.mean([p[edge]["mean_ns"] for p in zero])
            for p in points:
                if p["repeat"] != rep or p["shift_half"] == 0:
                    continue
                got = p[edge]["mean_ns"] - z
                want = p["shift_half"] * HALF_NS
                result["readback"].append({"repeat": rep, "edge": edge, "shift_half": p["shift_half"],
                                           "want_ns": want, "got_ns": got, "error_ps": (got - want) * 1e3})
                print(f"  repeat {rep} {edge}: {want:+6.1f} ns asked, {got:+9.4f} ns read, "
                      f"error {(got - want) * 1e3:+6.1f} ps")
    # repeatability: the same setting measured at different times (all shift 0 points, and each
    # shift's two repeats), the spread of the means
    print("\nrepeatability (the same setting measured again):")
    result["repeatability"] = {}
    for edge in ("a_rise", "a_fall", "b_rise", "b_fall"):
        zeros = [p[edge]["mean_ns"] for p in points if p["shift_half"] == 0]
        spread = (max(zeros) - min(zeros)) * 1e3
        result["repeatability"][edge] = {"zero_point_means_ns": zeros, "spread_ps": spread}
        print(f"  {edge}: {len(zeros)} measurements at shift 0, spread {spread:.1f} ps")
    print("\nskew, every edge equal: " + ", ".join(
        f"{edge} {together[edge]['mean_ns']:+.4f} ns" for edge in ("a_rise", "a_fall", "b_rise", "b_fall")))
    print("skew, edges apart (less the 800 / 1600 ns between them): " + ", ".join(
        f"{edge} {np.mean([p[edge]['mean_ns'] for p in points if p['shift_half'] == 0]) - off:+.4f} ns"
        for edge, off in (("a_rise", 800), ("a_fall", 800), ("b_rise", 1600), ("b_fall", 1600))))
    save(d, "calibrate", result, arrays)

    plt, fig, ax = styled("HRPWM phase 0: known shifts read back",
                          f"channel a against the reference · {scope.fs / 1e6:g} MS/s · "
                          f"{args.captures} captures of {scope.n} samples per point")
    for edge, marker in (("a_rise", "o"), ("a_fall", "s")):
        rb = [r for r in result["readback"] if r["edge"] == edge]
        ax.plot([r["want_ns"] for r in rb], [r["error_ps"] for r in rb], marker, color=COL["a"],
                markerfacecolor="none" if edge == "a_fall" else COL["a"], label=edge.replace("_", " "))
    ax.axhline(0, color=INK2, linewidth=0.8)
    for lim in (20, -20):
        ax.axhline(lim, color=GRID, linewidth=1, linestyle=(0, (4, 3)))
    ax.set_xlabel("shift asked (ns)")
    ax.set_ylabel("read back - asked (ps)")
    legend(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(d, "calibrate.png"), facecolor=SURFACE, dpi=150)
    print("saved", d)


def cmd_sweep(args):
    build = harness_present(args.board)
    d = out_dir(args, "sweep_" + args.ch)
    start, stop = (int(x) for x in args.codes.split(":"))
    codes = list(range(start, stop))
    scope = Scope(samples=args.samples)
    points, arrays = [], {}
    try:
        for c in codes:
            settings = dict(DEFAULTS)
            settings[args.ch + "_rise"] = DEFAULTS[args.ch + "_rise"] + c
            settings[args.ch + "_fall"] = DEFAULTS[args.ch + "_fall"] + c
            summ, raw, period, levels = run_point(scope, settings, args.captures, args.board)
            points.append({"code": c, "period_ns": period * 1e9, **summ})
            for k in (args.ch + "_rise", args.ch + "_fall"):
                arrays[f"c{c}_{k}"] = raw[k]
            print(f"code {c:+d}: rise {summ[args.ch + '_rise']['mean_ns']:.4f} ns, "
                  f"fall {summ[args.ch + '_fall']['mean_ns']:.4f} ns")
    finally:
        reg_write(DEFAULTS, args.board)
        scope.close()
    result = {"build": build, "channel": args.ch, "step_ns": HALF_NS, "points": points}
    for edge in ("rise", "fall"):
        m = np.array([p[f"{args.ch}_{edge}"]["mean_ns"] for p in points])
        fit = np.polyfit(codes, m, 1)
        steps = np.diff(m)
        inl = m - np.polyval(fit, codes)
        result[edge] = {"step_fit_ns": fit[0], "dnl_steps": (steps / fit[0] - 1).tolist(),
                        "inl_steps": (inl / fit[0]).tolist()}
        print(f"{edge}: step {fit[0]:.4f} ns, DNL {np.abs(steps / fit[0] - 1).max():.3f}, "
              f"INL {np.abs(inl / fit[0]).max():.3f} steps")
    save(d, "sweep", result, arrays)
    print("saved", d)


def cmd_waves(args):
    harness_present(args.board)
    d = out_dir(args, "waves")
    settings = dict(DEFAULTS)
    settings["a_rise"] += args.shift
    settings["a_fall"] += args.shift
    reg_write(settings, args.board)
    scope = Scope(samples=args.samples)
    try:
        _, period, levels, (tb, waves) = measure(scope, 1, keep_waves=True)
    finally:
        reg_write(DEFAULTS, args.board)
        scope.close()
    e = folded_edges(tb, waves[2])
    np.savez(os.path.join(d, "waves.npz"), t=tb, period=period, **{f"ch{c}": w for c, w in waves.items()})
    for edge, t_ref in (("rising", e[0]), ("falling", e[1])):
        plt, fig, ax = styled(f"Folded waveforms around the reference's {edge} edge",
                              f"a shifted {args.shift * HALF_NS:+g} ns · one capture of {scope.n} samples at "
                              f"{scope.fs / 1e6:g} MS/s · {BIN_S * 1e12:g} ps bins")
        x = ((tb - t_ref + period / 2) % period - period / 2) * 1e9
        order = np.argsort(x)
        for ch in (2, 3, 4):
            ax.plot(x[order], waves[ch][order], color=COL[CHANNELS[ch]], linewidth=1, label=CHANNELS[ch])
        ax.set_xlim(-15, 30)
        ax.set_xlabel(f"time from the reference's {edge} edge (ns)")
        ax.set_ylabel(f"V at the probe tip (x{scope.attenuation:g})")
        legend(ax)
        fig.tight_layout()
        fig.savefig(os.path.join(d, f"waves_{edge}.png"), facecolor=SURFACE, dpi=150)
    print("saved", d)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("info", "edges", "calibrate", "sweep", "waves"))
    ap.add_argument("--shift", type=int, default=0, help="waves: a's shift in half clocks")
    ap.add_argument("--isolated", action="store_true",
                    help="edges: set the channels' edges apart first (ISOLATED; reported delays include its 800 / 1600 ns)")
    ap.add_argument("--board", default=BOARD)
    ap.add_argument("--captures", type=int, default=8, help="captures per point")
    ap.add_argument("--samples", type=int, default=2 ** 21, help="samples per capture")
    ap.add_argument("--ch", choices=("a", "b"), default="a")
    ap.add_argument("--codes", default="-4:5", help="sweep codes start:stop (half clocks)")
    ap.add_argument("--out")
    args = ap.parse_args()
    {"info": cmd_info, "edges": cmd_edges, "calibrate": cmd_calibrate, "sweep": cmd_sweep,
     "waves": cmd_waves}[args.command](args)


if __name__ == "__main__":
    main()
