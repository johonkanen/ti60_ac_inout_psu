#!/usr/bin/env python3
"""High-resolution PWM measurements with the ADP3450 (docs/hrpwm_plan.md, "Measuring with the scope").

The FPGA's hrpwm_harness (fpga/source/hrpwm/hrpwm_harness.vhd) is set through the board's /reg
(firmware/apps/scope/src/hrpwm_regs.c); the scope keeps the device open and takes free-running
captures of all four probes at 100 MS/s:

    CH1 trigger (GPIOR_24)   CH2 reference (GPIOR_N_13)   CH3 channel a (GPIOR_P_16)   CH4 channel b (GPIOR_P_18)

Scheme A (phase 1): the harness's outputs switch in a fast clock domain through DDIO registers, so
an edge is placed in fine steps of half a fast clock (the harness's register 10 gives the clock).
Channel a is the PWM under test, symmetric around its center: rise = center - floor(duty / 2),
fall = rise + duty, in fine steps. The defaults keep each channel's edges an eighth of a period
or more from the others' (switching together they move each other's edges, phase 0).

The edges are far faster than the 10 ns sample period, so each capture is folded into equivalent
time: the outputs repeat every period exactly and the period is not a whole number of samples, so
the samples of thousands of periods fall at every phase of it. The period and phase come from a
straight-line fit to the reference's rising edges, refined from their drift over the capture;
every sample of every channel is placed by its phase and averaged into 25 ps bins, and the edges
are the mid-level crossings of those waveforms. a's and b's edges are timed against the
reference's (the nearest of the same direction). One value per capture and edge; the spread over
captures is the measurement's own noise. Each rising edge's 20-80 % time in the folded waveform
is kept too: jitter widens it (in quadrature with the edge's own shape).

    measure.py info                         the harness's registers
    measure.py edges                        a and b against the reference at the current settings
    measure.py calibrate                    known shifts of a (half and whole fast clocks), repeatability
    measure.py sweep --what center --codes -8:9
                                            a's center moved by each code (both edges a step each),
                                            or its duty (--what duty: one edge a step each code)
    measure.py sweep --what tap [--codes=0:96]
                                            b's pin through the carry delay line, tap by tap
    measure.py sweep --what pwm --codes=-32:33 [--step 20] [--per-clock 58.8]
                                            b as a PWM through the delay line, its duty stepped
    measure.py waves [--shift N]            the folded waveforms around the reference's edges and
                                            a's, a's center moved by N fine steps
    measure.py steps [--codes 0:5]          a's rising edge folded at several codes, overlaid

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
REG = {"period": 0, "ref_rise": 1, "ref_fall": 2, "a_center": 3, "a_duty": 4, "b_rise": 5, "b_fall": 6,
       "trigger": 7, "build": 8, "periods": 9, "fast_khz": 10, "scheme": 11, "applied": 12,
       "tap": 13, "line_on": 14, "taps": 15, "b_center": 16, "b_duty": 17, "per_clock": 18, "b_mode": 19, "table_word": 20,
       "table_taps": 21, "table_sum": 22}
SETTINGS = ("period", "ref_rise", "ref_fall", "a_center", "a_duty", "b_rise", "b_fall", "trigger")
CHANNELS = {1: "trigger", 2: "ref", 3: "a", 4: "b"}


def defaults(period):
    """hrpwm_pkg's hrpwm_default_settings: fine steps of a period of period fast clocks."""
    f = 2 * period
    return {"period": period, "ref_rise": f // 8, "ref_fall": 5 * f // 8, "a_center": 3 * f // 8,
            "a_duty": f // 4, "b_rise": 7 * f // 10, "b_fall": 8 * f // 10, "trigger": 16}


# --- the board's registers -------------------------------------------------------------------------

def reg_read(name, n=1, board=BOARD):
    with urllib.request.urlopen(f"http://{board}/reg?a={BASE + REG[name]}&n={n}", timeout=5) as r:
        return json.load(r)["v"]


class Harness:
    """The harness on the board: its build, its fast clock, and settings written as a whole."""

    def __init__(self, board=BOARD):
        self.board = board
        v = reg_read("period", 13, board)
        regs = dict(zip(REG, v))
        if regs["build"] >> 16 != 0x4850 or regs["scheme"] != 1:
            sys.exit(f"no scheme A HRPWM harness in the FPGA image (build {regs['build']:#x}, "
                     f"scheme {regs['scheme']}): load a harness image")
        self.build = {"outdelay_a": (regs["build"] >> 8) & 0xff, "outdelay_b": regs["build"] & 0xff,
                      "fast_khz": regs["fast_khz"]}
        self.fast_hz = regs["fast_khz"] * 1e3
        self.step_ns = 0.5e9 / self.fast_hz                  # one fine step: half a fast clock
        self.period = round(5.008e-6 * self.fast_hz)         # gen_peri.py's default, about 200 kHz
        self.defaults = defaults(self.period)

    def write(self, settings):
        """Writes the settings (names of SETTINGS) and waits until the fast domain has taken them
        and a whole period has run with them."""
        before = reg_read("applied", board=self.board)[0]
        for name in SETTINGS:
            if name not in settings:
                continue
            req = urllib.request.Request(
                f"http://{self.board}/reg?a={BASE + REG[name]}&w={int(settings[name])}", method="POST", data=b"")
            with urllib.request.urlopen(req, timeout=5) as r:
                got = json.load(r)["v"][0]
            if got != int(settings[name]) & 0xffffffff:
                sys.exit(f"{name}: wrote {settings[name]}, reads {got}")
        t0 = time.time()
        while reg_read("applied", board=self.board)[0] == before:
            if time.time() - t0 > 2:
                sys.exit("the harness did not take the settings (is its fast clock running?)")
            time.sleep(0.001)
        time.sleep(0.0002)

    def set_register(self, name, value):
        """A bus-side register outside the settings (the delay line's): written, read back."""
        req = urllib.request.Request(f"http://{self.board}/reg?a={BASE + REG[name]}&w={int(value)}",
                                     method="POST", data=b"")
        with urllib.request.urlopen(req, timeout=5) as r:
            got = json.load(r)["v"][0]
        if got != int(value):
            sys.exit(f"{name}: wrote {value}, reads {got}")
        time.sleep(0.002)

    def load_table(self, table):
        """tap_table.py's table into the harness, checked by the sum it keeps of the taps written."""
        taps = list(table["rise"]) + list(table["fall"])
        self.set_register("table_word", 0)
        for i in range(0, 512, 4):
            word = sum(t << (8 * j) for j, t in enumerate(taps[i:i + 4]))
            req = urllib.request.Request(f"http://{self.board}/reg?a={BASE + REG['table_taps']}&w={word}",
                                         method="POST", data=b"")
            urllib.request.urlopen(req, timeout=5).read()
        word, _, total = reg_read("table_word", 3, self.board)
        if total != sum(taps) or word != 0:
            sys.exit(f"the table did not load: sum {total} for {sum(taps)}, word {word}")

    def settings(self):
        return dict(zip(SETTINGS, reg_read("period", len(SETTINGS), board=self.board)))

    def expect(self, s):
        """Where each channel's rise and fall are, in seconds from the reference's rising edge, for
        settings s (hrpwm_pkg's arithmetic)."""
        f = 2 * s["period"]
        step = self.step_ns * 1e-9
        d = min(s["a_duty"], f - 1)
        a_rise = (s["a_center"] - d // 2) % f
        a_fall = (a_rise + d) % f
        at = lambda fine: ((fine - s["ref_rise"]) % f) * step
        return {"ref": (0.0, at(s["ref_fall"])), "a": (at(a_rise), at(a_fall)),
                "b": (at(s["b_rise"]), at(s["b_fall"]))}

    def at(self, **changes):
        """The defaults with changes, a's center and duty as offsets from the defaults'."""
        s = dict(self.defaults)
        s["a_center"] += changes.get("center", 0)
        s["a_duty"] += changes.get("duty", 0)
        return s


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
        r = nearest(folded_edges(tb, w)[0], period / 4, period)
        if r is None:
            return period, t0
        centres.append((0.5 * (i0 + i1) / fs - t0) / period)      # in periods
        positions.append(r - period / 4)                           # the edge's offset from t0
    slope, offset = np.polyfit(centres, positions, 1)
    return period + slope, t0 + offset


def folded_edges(tb, w):
    """The mid-level crossings of a folded waveform: (rising times, falling times, low, high), the
    times as arrays (none: empty)."""
    lo, hi = np.percentile(w, [0.5, 99.5])
    if hi - lo < 0.5:
        return np.array([]), np.array([]), lo, hi
    w = np.convolve(w, np.ones(SMOOTH) / SMOOTH, mode="same")    # SMOOTH bins: 100 ps at 25 ps
    mid = 0.5 * (lo + hi)
    above = w > mid
    i = np.nonzero(above[1:] != above[:-1])[0]
    t = tb[i] + (mid - w[i]) / (w[i + 1] - w[i]) * (tb[1] - tb[0])
    rising = above[i + 1]
    return t[rising], t[~rising], lo, hi


def nearest(times, target, period, within=5e-9):
    """The time of times nearest target around the period, None if there is none within the
    window (an edge is where the settings put it, to within the channels' skews; b's pin, driven
    by the carry delay line, comes up to several ns later: its window is wider)."""
    if len(times) == 0:
        return None
    d = (times - target + period / 2) % period - period / 2
    i = int(np.argmin(np.abs(d)))
    return float(times[i]) if abs(d[i]) < within else None


def edge_width(tb, w, t_edge, lo, hi):
    """The 20-80 % time of the folded waveform's edge at t_edge (s)."""
    if t_edge is None:
        return np.nan
    dt = tb[1] - tb[0]
    i = int(round(t_edge / dt))
    span = int(8e-9 / dt)
    seg = np.convolve(w, np.ones(SMOOTH) / SMOOTH, mode="same")[max(0, i - span):i + span]
    t = tb[max(0, i - span):i + span]
    if len(seg) < 4:
        return np.nan
    rising = seg[-1] > seg[0]
    v = seg if rising else -seg
    a, b = (lo + 0.2 * (hi - lo), lo + 0.8 * (hi - lo)) if rising else (-(lo + 0.8 * (hi - lo)), -(lo + 0.2 * (hi - lo)))
    ta = t[np.argmax(v > a)]
    tb_ = t[np.argmax(v > b)]
    return tb_ - ta


def measure(scope, captures, expect, keep_waves=False):
    """Delays of a's and b's edges from the reference's, one value per capture:
    {"a_rise": array (s), ..., "width_ref": ...}, the mean period, the levels, and the last
    capture's folded waveforms and edges if asked. expect (Harness.expect) says where each edge
    is from the reference's rising edge: each edge is the crossing nearest it."""
    out = {k: [] for k in ("a_rise", "a_fall", "b_rise", "b_fall", "width_ref", "width_a", "width_b")}
    periods, levels, last = [], {}, None
    for _ in range(captures):
        data = scope.capture()
        tb, waves, period = fold(data, scope.fs)
        periods.append(period)
        cross = {ch: folded_edges(tb, w) for ch, w in waves.items()}
        ref_r = nearest(cross[2][0], period / 4, period)
        e = {}
        for ch, name in ((2, "ref"), (3, "a"), (4, "b")):
            r_at, f_at = expect[name]
            win = 15e-9 if name == "b" else 5e-9
            e[ch] = (None if ref_r is None else nearest(cross[ch][0], ref_r + r_at, period, win),
                     None if ref_r is None else nearest(cross[ch][1], ref_r + f_at, period, win),
                     cross[ch][2], cross[ch][3])
        ref_r, ref_f = e[2][0], e[2][1]
        if ref_r is None or ref_f is None:
            print("  a capture without the reference's edges where expected: left out", flush=True)
            ref_r = ref_f = np.nan
        wrap = lambda d: ((d + period / 2) % period) - period / 2
        for ch, name in ((3, "a"), (4, "b")):
            r, f = e[ch][0], e[ch][1]
            out[name + "_rise"].append(wrap(r - ref_r) if r is not None else np.nan)
            out[name + "_fall"].append(wrap(f - ref_f) if f is not None else np.nan)
            if r is None or f is None:
                print(f"  CH{ch}: an edge not where expected in the folded waveform", flush=True)
        for ch, name in ((2, "ref"), (3, "a"), (4, "b")):
            out["width_" + name].append(edge_width(tb, waves[ch], e[ch][0], e[ch][2], e[ch][3]))
        for ch in CHANNELS:
            levels.setdefault(ch, []).append(cross[ch][2:])
        if keep_waves:
            last = (tb, waves, e)
    out = {k: np.array(v, dtype=float) for k, v in out.items()}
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


def describe(h, scope, captures):
    return (f"{h.fast_hz / 1e6:g} MHz fast clock, {h.step_ns * 1e3:g} ps steps · {scope.fs / 1e6:g} MS/s, "
            f"{captures} x {scope.n / 2**20:g} M samples a point")


def cmd_info(args):
    values = reg_read("period", len(REG), board=args.board)
    for name, v in zip(REG, values):
        print(f"  {BASE + REG[name]}  {name:9s} {v:#x}" if name == "build" else
              f"  {BASE + REG[name]}  {name:9s} {v}")


def cmd_edges(args):
    h = Harness(args.board)
    scope = Scope(samples=args.samples)
    try:
        d, period, levels = measure(scope, args.captures, h.expect(h.settings()))
    finally:
        scope.close()
    print(f"period {period * 1e9:.3f} ns, {scope.fs / 1e6:g} MS/s, x{scope.attenuation:g} probes, {h.build}")
    for ch, (lo, hi) in levels.items():
        print(f"  CH{ch} {CHANNELS[ch]:8s} {lo:+.2f} .. {hi:+.2f} V")
    for k, v in d.items():
        print_summary(k, summary(v))


def run_point(h, scope, settings, captures):
    h.write(settings)
    d, period, levels = measure(scope, captures, h.expect(settings))
    return {k: summary(v) for k, v in d.items()}, d, period, levels


def cmd_calibrate(args):
    """Known shifts of a's center (both edges), in fine steps and whole clocks, each point twice in
    alternating order; b and the reference stay (the measurement's stability)."""
    h = Harness(args.board)
    d = out_dir(args, "calibrate")
    shifts = [0, 1, 2, -1, 0, 4, -2, 0, 8, 0]
    scope = Scope(samples=args.samples)
    points, arrays = [], {}
    try:
        for rep in range(2):
            for s in shifts:
                summ, raw, period, levels = run_point(h, scope, h.at(center=s), args.captures)
                points.append({"repeat": rep, "shift": s, "period_ns": period * 1e9, **summ})
                for k, v in raw.items():
                    arrays[f"r{rep}_s{s}_{k}_{len(points)}"] = v
                print(f"repeat {rep}, a's center {s:+d} steps ({s * h.step_ns:+.3f} ns): "
                      f"rise {summ['a_rise']['mean_ns']:.4f}, fall {summ['a_fall']['mean_ns']:.4f} ns")
    finally:
        h.write(h.defaults)
        scope.close()
    result = {"build": h.build, "step_ns": h.step_ns, "fs": scope.fs, "samples": scope.n,
              "captures_per_point": args.captures, "points": points, "readback": [], "repeatability": {}}
    print("\nknown shifts read back (against shift 0 of the same repeat):")
    for rep in range(2):
        zero = [p for p in points if p["repeat"] == rep and p["shift"] == 0]
        for edge in ("a_rise", "a_fall"):
            z = np.mean([p[edge]["mean_ns"] for p in zero])
            for p in points:
                if p["repeat"] != rep or p["shift"] == 0:
                    continue
                got, want = p[edge]["mean_ns"] - z, p["shift"] * h.step_ns
                result["readback"].append({"repeat": rep, "edge": edge, "shift": p["shift"], "want_ns": want,
                                           "got_ns": got, "error_ps": (got - want) * 1e3})
                print(f"  repeat {rep} {edge}: {want:+7.3f} ns asked, {got:+8.4f} ns read, "
                      f"error {(got - want) * 1e3:+6.1f} ps")
    print("\nrepeatability (shift 0, every time it was measured):")
    for edge in ("a_rise", "a_fall", "b_rise", "b_fall"):
        zeros = [p[edge]["mean_ns"] for p in points if p["shift"] == 0]
        spread = (max(zeros) - min(zeros)) * 1e3
        result["repeatability"][edge] = {"means_ns": zeros, "spread_ps": spread}
        print(f"  {edge}: {len(zeros)} measurements, spread {spread:.1f} ps")
    save(d, "calibrate", result, arrays)

    plt, fig, ax = styled("Known shifts of channel a read back", describe(h, scope, args.captures))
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
    """a's center (both edges move a step each code) or duty (rise and fall take turns) over codes,
    offsets from the defaults; each edge's position against its fit line: step, DNL, INL."""
    h = Harness(args.board)
    if args.what == "tap":
        return sweep_taps(args, h)
    if args.what == "pwm":
        return sweep_pwm(args, h)
    d = out_dir(args, f"sweep_{args.what}")
    start, stop = (int(x) for x in args.codes.split(":"))
    codes = np.arange(start, stop)
    scope = Scope(samples=args.samples)
    points, arrays = [], {}
    try:
        for c in codes:
            summ, raw, period, levels = run_point(h, scope, h.at(**{args.what: int(c)}), args.captures)
            points.append({"code": int(c), "period_ns": period * 1e9, **summ})
            for k, v in raw.items():
                arrays[f"c{c}_{k}"] = v
            print(f"{args.what} {c:+d}: rise {summ['a_rise']['mean_ns']:9.4f} ns, fall {summ['a_fall']['mean_ns']:9.4f} ns "
                  f"(+- {summ['a_rise']['sem_ns'] * 1e3:.1f}, {summ['a_fall']['sem_ns'] * 1e3:.1f} ps), "
                  f"width a {summ['width_a']['mean_ns']:.3f} ns", flush=True)
    finally:
        h.write(h.defaults)
        scope.close()

    # the edges' ideal positions: center code c moves both edges c steps; duty code c moves the
    # rise by -floor((D0 + c) / 2) and the fall by +ceil(...) relative to the defaults' D0
    d0 = h.defaults["a_duty"]
    if args.what == "center":
        ideal = {"rise": codes.astype(float), "fall": codes.astype(float)}
    else:
        ideal = {"rise": -((d0 + codes) // 2 - d0 // 2).astype(float),
                 "fall": ((d0 + codes) - (d0 + codes) // 2 - (d0 - d0 // 2)).astype(float)}
    result = {"build": h.build, "what": args.what, "step_ns": h.step_ns, "codes": codes.tolist(),
              "points": points}
    for edge in ("rise", "fall"):
        m = np.array([p[f"a_{edge}"]["mean_ns"] for p in points])
        sem = np.array([p[f"a_{edge}"]["sem_ns"] for p in points])
        x = ideal[edge]
        moving = np.ptp(x) > 0
        if moving:
            slope, offset = np.polyfit(x, m, 1)
            inl = (m - (offset + slope * x)) / slope
            # DNL over the codes where this edge moves
            dx = np.diff(x)
            dm = np.diff(m)
            dnl = np.where(dx != 0, dm / np.where(dx == 0, 1, dx) / slope - 1, np.nan)
        else:
            slope, offset, inl, dnl = np.nan, float(np.mean(m)), (m - np.mean(m)) / h.step_ns, np.full(len(m) - 1, np.nan)
        result[edge] = {"mean_ns": m.tolist(), "sem_ns": sem.tolist(), "ideal_steps": x.tolist(),
                        "step_fit_ns": float(slope), "inl_steps": inl.tolist(), "dnl_steps": dnl.tolist()}
        if moving:
            print(f"{edge}: step {slope * 1e3:.1f} ps ({h.step_ns * 1e3:.1f} asked), "
                  f"DNL {np.nanmin(dnl):+.3f} .. {np.nanmax(dnl):+.3f}, INL {inl.min():+.3f} .. {inl.max():+.3f} steps")
        else:
            print(f"{edge}: does not move, spread {np.ptp(m) * 1e3:.1f} ps")
    save(d, "sweep", result, arrays)

    sub = describe(h, scope, args.captures)
    what = "center" if args.what == "center" else "duty"
    # 1: each edge against its ideal position (residual)
    plt, fig, ax = styled(f"Channel a's edges against the ideal, {what} sweep", sub)
    for edge, marker in (("rise", "o"), ("fall", "s")):
        r = result[edge]
        y = np.array(r["inl_steps"]) * h.step_ns * 1e3 if not np.isnan(r["step_fit_ns"]) else \
            (np.array(r["mean_ns"]) - np.mean(r["mean_ns"])) * 1e3
        ax.errorbar(codes, y, yerr=np.array(r["sem_ns"]) * 1e3, fmt=marker + "-", color=COL["a"], linewidth=1,
                    markerfacecolor="none" if edge == "fall" else COL["a"], label=f"{edge} (INL)")
    ax.axhline(0, color=INK2, linewidth=0.8)
    ax.set_xlabel(f"{what} code (fine steps from the default)")
    ax.set_ylabel("position - fit line (ps)")
    legend(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(d, "inl.png"), facecolor=SURFACE, dpi=150)
    # 2: the step between codes
    plt, fig, ax = styled(f"Channel a's step from code to code, {what} sweep", sub)
    for edge, marker in (("rise", "o"), ("fall", "s")):
        m = np.array(result[edge]["mean_ns"])
        dm = np.diff(m) * 1e3
        dx = np.diff(np.array(result[edge]["ideal_steps"]))
        sel = dx != 0
        ax.plot((codes[:-1] + 0.5)[sel], (dm / np.where(dx == 0, 1, dx))[sel], marker, color=COL["a"],
                markerfacecolor="none" if edge == "fall" else COL["a"], label=edge)
    ax.axhline(h.step_ns * 1e3, color=INK2, linewidth=0.8, linestyle=(0, (4, 3)))
    ax.set_xlabel(f"between {what} codes")
    ax.set_ylabel("step (ps)")
    legend(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(d, "steps.png"), facecolor=SURFACE, dpi=150)
    print("saved", d)


def sweep_taps(args, h):
    """b's pin through the carry delay line: each tap's delay, b's rise and fall against the
    reference's (b's settings at the defaults), tap after tap. Saves sweep.json with what="tap"
    (plot_linearity.py draws it)."""
    taps = reg_read("taps", board=args.board)[0]
    start, stop = (int(x) for x in args.codes.split(":")) if args.codes != "-8:9" else (0, taps)
    codes = np.arange(start, min(stop, taps))
    d = out_dir(args, "sweep_tap")
    h.write(h.defaults)
    h.set_register("line_on", 1)
    scope = Scope(samples=args.samples)
    points, arrays = [], {}
    try:
        for c in codes:
            h.set_register("tap", int(c))
            raw, period, levels = measure(scope, args.captures, h.expect(h.defaults))
            summ = {k: summary(v) for k, v in raw.items()}
            points.append({"code": int(c), "period_ns": period * 1e9, **summ})
            for k in ("b_rise", "b_fall"):
                arrays[f"c{c}_{k}"] = raw[k]
            print(f"tap {c:3d}: rise {summ['b_rise']['mean_ns']:9.4f} ns, fall {summ['b_fall']['mean_ns']:9.4f} ns "
                  f"(+- {summ['b_rise']['sem_ns'] * 1e3:.1f}, {summ['b_fall']['sem_ns'] * 1e3:.1f} ps)", flush=True)
    finally:
        h.set_register("tap", 0)
        scope.close()
    result = {"build": h.build, "what": "tap", "step_ns": h.step_ns, "codes": codes.tolist(), "points": points}
    save(d, "sweep", result, arrays)
    print("saved", d)


def sweep_pwm(args, h):
    """b as a PWM (scheme C: whole fast clocks and the delay line's taps): its duty in steps of
    --step 1/256 fast clocks, --codes steps from a tenth of the period, about a fixed center. The
    points are measured in a shuffled order, so that a drift does not look like a slope. Saves
    sweep.json with what="pwm" (plot_pwm.py draws it)."""
    start, stop = (int(x) for x in args.codes.split(":"))
    codes = np.arange(start, stop)
    unit = h.step_ns * 2 / 256                         # ns in 1/256 fast clock
    center, duty0 = 192 * h.period + args.center, 256 * h.period // 10
    d = out_dir(args, "sweep_pwm")
    h.write(h.defaults)
    if args.per_clock:
        h.set_register("per_clock", round(args.per_clock * 256))
    h.set_register("line_on", 1)
    h.set_register("b_center", center)
    if args.table:
        with open(args.table) as f:
            h.load_table(json.load(f))
    h.set_register("b_mode", 2 if args.table else 1)
    per_clock = reg_read("per_clock", board=args.board)[0] / 256
    ref = h.defaults["ref_rise"] * h.step_ns
    scope = Scope(samples=args.samples)
    points = {}
    try:
        for c in np.random.default_rng(1).permutation(codes):
            duty = duty0 + int(c) * args.step
            h.set_register("b_duty", duty)
            rise, fall = center - duty // 2, center - duty // 2 + duty
            expect = h.expect(h.defaults)
            expect["b"] = tuple((x * unit - ref) * 1e-9 for x in (rise, fall))
            raw, period, _ = measure(scope, args.captures, expect)
            summ = {k: summary(v) for k, v in raw.items()}
            points[int(c)] = {"code": int(c), "duty": duty, "rise_set_ns": rise * unit, "fall_set_ns": fall * unit,
                              "period_ns": period * 1e9, **{k: summ[k] for k in ("b_rise", "b_fall")}}
    finally:
        h.set_register("b_mode", 0)
        scope.close()
    result = {"build": h.build, "what": "pwm", "unit_ns": unit, "step": args.step, "taps_per_clock": per_clock, "table": args.table,
              "center": center, "codes": codes.tolist(), "points": [points[int(c)] for c in codes]}
    save(d, "sweep", result, {})
    print("saved", d)


def plot_waves(d, h, scope, period, tb, waves, e, title_extra):
    for edge, idx in (("rising", 0), ("falling", 1)):
        plt, fig, ax = styled(f"Folded waveforms at the {edge} edges, each channel around its own edge",
                              f"{title_extra} · {describe(h, scope, 1)} · {BIN_S * 1e12:g} ps bins")
        for ch in (2, 3, 4):
            t_edge = e[ch][idx]
            if t_edge is None:
                continue
            x = ((tb - t_edge + period / 2) % period - period / 2) * 1e9
            order = np.argsort(x)
            ax.plot(x[order], waves[ch][order], color=COL[CHANNELS[ch]], linewidth=1, label=CHANNELS[ch])
        ax.set_xlim(-10, 25)
        ax.set_xlabel(f"time from the channel's own {edge} edge (ns)")
        ax.set_ylabel(f"V at the probe tip (x{scope.attenuation:g})")
        legend(ax)
        fig.tight_layout()
        fig.savefig(os.path.join(d, f"waves_{edge}.png"), facecolor=SURFACE, dpi=150)


def cmd_waves(args):
    h = Harness(args.board)
    d = out_dir(args, "waves")
    settings = h.at(center=args.shift)
    h.write(settings)
    scope = Scope(samples=args.samples)
    try:
        _, period, levels, (tb, waves, e) = measure(scope, 1, h.expect(settings), keep_waves=True)
    finally:
        h.write(h.defaults)
        scope.close()
    np.savez(os.path.join(d, "waves.npz"), t=tb, period=period, **{f"ch{c}": w for c, w in waves.items()})
    plot_waves(d, h, scope, period, tb, waves, e, f"a's center {args.shift:+d} steps")
    print("saved", d)


def cmd_steps(args):
    """a's rising edge folded at several center codes, drawn against the reference's rising edge:
    the fine steps as the scope sees them."""
    h = Harness(args.board)
    d = out_dir(args, "steps")
    start, stop = (int(x) for x in args.codes.split(":"))
    scope = Scope(samples=args.samples)
    curves = {}
    try:
        for c in range(start, stop):
            settings = h.at(center=c)
            h.write(settings)
            _, period, levels, (tb, waves, e) = measure(scope, 1, h.expect(settings), keep_waves=True)
            curves[c] = (tb, waves[3], e[2][0], period, e[3][0])
    finally:
        h.write(h.defaults)
        scope.close()
    plt, fig, ax = styled("Channel a's rising edge at successive center codes",
                          f"one capture each, against the reference · {describe(h, scope, 1)}")
    import matplotlib.colors as mc
    base = np.array(mc.to_rgb(COL["a"]))
    first = min(curves)
    offset = None
    for i, (c, (tb, w, t_ref, period, t_a)) in enumerate(sorted(curves.items())):
        x = ((tb - t_ref + period / 2) % period - period / 2) * 1e9
        if offset is None:
            offset = ((t_a - t_ref + period / 2) % period - period / 2) * 1e9
        order = np.argsort(x)
        shade = 0.45 + 0.55 * i / max(1, len(curves) - 1)
        ax.plot(x[order] - offset, w[order], color=base * shade, linewidth=1, label=f"code {c:+d}")
    ax.set_xlim(-4, 4 + (stop - start) * h.step_ns)
    ax.set_xlabel(f"time from code {first:+d}'s edge (ns)")
    ax.set_ylabel(f"V at the probe tip (x{scope.attenuation:g})")
    legend(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(d, "steps_overlay.png"), facecolor=SURFACE, dpi=150)
    np.savez(os.path.join(d, "steps.npz"), **{f"c{c}_ch3": v[1] for c, v in curves.items()},
             **{f"c{c}_t": v[0] for c, v in curves.items()})
    print("saved", d)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("info", "edges", "calibrate", "sweep", "waves", "steps"))
    ap.add_argument("--board", default=BOARD)
    ap.add_argument("--captures", type=int, default=8, help="captures per point")
    ap.add_argument("--samples", type=int, default=2 ** 21, help="samples per capture")
    ap.add_argument("--what", choices=("center", "duty", "tap", "pwm"), default="center",
                    help="sweep: what moves (tap: b's pin through the carry delay line, --codes default all taps)")
    ap.add_argument("--codes", default="-8:9", help="sweep, steps: codes start:stop (fine steps)")
    ap.add_argument("--step", type=int, default=20, help="sweep pwm: duty step, 1/256 fast clock (20: 98 ps)")
    ap.add_argument("--center", type=int, default=0, help="sweep pwm: center's offset, 1/256 fast clock")
    ap.add_argument("--per-clock", type=float, help="sweep pwm: the line's taps in a fast clock (its calibration)")
    ap.add_argument("--table", help="sweep pwm: tap_table.py's json, used in place of --per-clock")
    ap.add_argument("--shift", type=int, default=0, help="waves: a's center in fine steps from the default")
    ap.add_argument("--out")
    args = ap.parse_args()
    {"info": cmd_info, "edges": cmd_edges, "calibrate": cmd_calibrate, "sweep": cmd_sweep,
     "waves": cmd_waves, "steps": cmd_steps}[args.command](args)


if __name__ == "__main__":
    main()
