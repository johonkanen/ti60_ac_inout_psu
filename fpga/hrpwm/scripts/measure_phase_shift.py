#!/usr/bin/env python3
"""The phase shift modulator with fine edges (source/hrpwm/fine_phase_shift_harness.vhd) on the
ADP3450: output n on CHn: 1 primary high, 2 primary low, 3 secondary high, 4 secondary low. The
scope and the folding are measure.py's; the reference it folds on is output 2 (CH2).

    measure_phase_shift.py info
    measure_phase_shift.py taps [--captures 4] --out DIR
                               every output's line, tap by tap, all four at once: the manual pattern,
                               every edge 250 ns or more from the others, output 2 too, whose own
                               taps are then timed against output 1's still ones in a second part
    measure_phase_shift.py slots [--rounds 4] [--taps 32,44,..] --out DIR
                               the six fast clock edges in a pwm clock, how even they are, at several taps
    measure_phase_shift.py trims --out FILE.json
                               the pins' fixed offsets measured, trimmed out and measured again
    measure_phase_shift.py tables TAPS_DIR [TAPS_DIR ...] --out FILE.json
                               the calibration tables from them (tap_table.py's choice of taps)
    measure_phase_shift.py load FILE.json                       the tables or the trims in it
    measure_phase_shift.py store TABLES.json TRIMS.json [--image CRC]
                               both into the board's flash: its firmware loads them at every start
                               of the image they were measured on (files from before 2026-12-24 do
                               not name it: --image does)
    measure_phase_shift.py phase --codes=-32:33 [--step 25] [--tables FILE.json] --out DIR
                               the modulator running: the phase stepped (25: 98 ps), the
                               secondary's edges against the primary's, and the dead times
    measure_phase_shift.py waves [--phase N] --out FILE.png     the four outputs over a period

Times are set in 1/2048 of the 125 MHz pwm clock, 3.90625 ps.
"""
import argparse
import json
import os
import struct
import sys
import time
import urllib.request
import zlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves it out
import measure as m  # noqa: E402

UNIT_PS = 8000 / 2048
REG = {"period": 0, "phase": 1, "deadtime": 2, "mode": 3, "tap": 4, "build": 8, "periods": 9, "fast_khz": 10,
       "scheme": 11, "applied": 12, "taps": 15, "pattern": 16, "trims": 24, "table_word": 32, "table_taps": 33, "table_sum": 34}
RUN, PATTERN = 1, 2
# the manual pattern, pwm clocks: rises and falls of outputs 1 .. 4, all at least 31 clocks apart
PATTERN_CLOCKS = [(60, 373), (100, 413), (140, 453), (180, 493)]
PERIOD = 626
FAST_PS = 8000 / 6


class Board:
    def __init__(self, address=m.BOARD):
        self.address = address
        v = self.read("build", 5)
        if v[0] >> 16 != 0x4850 or v[3] != 2:
            sys.exit(f"no phase shift harness in the FPGA image (scheme {v[3]})")
        self.fast_khz = v[2]

    def read(self, name, n=1):
        with urllib.request.urlopen(f"http://{self.address}/reg?a={m.BASE + REG[name]}&n={n}", timeout=5) as r:
            return json.load(r)["v"]

    def post(self, register, value):
        req = urllib.request.Request(f"http://{self.address}/reg?a={m.BASE + register}&w={int(value) & 0xffffffff}",
                                     method="POST", data=b"")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)["v"][0]

    def get_json(self, path, method="GET", data=None):
        req = urllib.request.Request(f"http://{self.address}{path}", method=method, data=data)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    def image(self):
        """The CRC-32 of the application image running, as the update page shows it; None for another."""
        f = self.get_json("/update")["fpga"]
        return f["image"]["crc32"] if f["role"] == "application" and "image" in f else None

    def set(self, **values):
        """Writes settings, one after the other, and waits until the modulator uses them."""
        for name, value in values.items():
            if self.post(REG[name], value) != int(value) & 0xffffffff:
                sys.exit(f"{name}: {value} not taken")
        time.sleep(0.003)

    def set_pattern(self, clocks):
        for i, t in enumerate(x for pair in clocks for x in pair):
            self.post(REG["pattern"] + i, round(t * 2048))
        time.sleep(0.003)

    def set_trims(self, trims):
        """trims: output 1's rise and fall, output 2's, ... in 1/2048 clock. The outputs stop meanwhile."""
        mode = self.read("mode")[0]
        self.set(mode=0)
        time.sleep(0.01)
        for i, t in enumerate(trims):
            if self.post(REG["trims"] + i, t) != t:
                sys.exit(f"trim {i}: {t} not taken")
        self.set(mode=mode)

    def load(self, tables):
        """tables: [{"rise": taps, "fall": taps}, ...] for outputs 1 .. 4: 256 taps for each of the
        six fast clocks one after the other, or 256 for all six."""
        for i, (o, e) in enumerate((o, e) for o in tables for e in ("rise", "fall")):
            taps = [int(t) for t in o[e]] * (6 if len(o[e]) == 256 else 1)
            assert len(taps) == 1536
            self.post(REG["table_word"], 512 * i)
            for n in range(0, len(taps), 4):
                self.post(REG["table_taps"], sum(t << (8 * j) for j, t in enumerate(taps[n:n + 4])))
            word, _, total = self.read("table_word", 3)
            if total != sum(taps) or word != 512 * i + 384:
                sys.exit(f"table {i} did not load: sum {total} for {sum(taps)}")


def edges(scope, captures, expect, reference, windows=20e-9):
    """Every output's rise and fall, seconds from output reference's rise, one row a capture:
    {(output, "rise" | "fall"): array}. expect gives where to look, seconds from output 2's rise,
    by output: (rise, fall)."""
    out = {(o, e): [] for o in range(1, 5) for e in ("rise", "fall")}
    period = 0
    for _ in range(captures):
        tb, waves, period = m.fold(scope.capture(), scope.fs)
        cross = {ch: m.folded_edges(tb, w) for ch, w in waves.items()}
        zero = m.nearest(cross[2][0], period / 4, period)
        if zero is None:
            print("  a capture did not fold: left out", flush=True)
            continue
        got = {(o, e): m.nearest(cross[o][i], zero + expect[o][i], period, windows)
               for o in range(1, 5) for i, e in enumerate(("rise", "fall"))}
        for k, v in got.items():
            base = got[(reference, "rise")]
            if v is None or base is None:
                print(f"  output {k[0]}'s {k[1]} not where expected", flush=True)
                out[k].append(np.nan)
            else:
                # -1/4 .. 3/4 of a period: no edge of the modulator or the pattern is at that limit,
                # as output 2's rise is at half a period
                out[k].append((v - base + period / 4) % period - period / 4)
    return {k: np.array(v) for k, v in out.items()}, period


def stats(v):
    v = v[np.isfinite(v)] * 1e12
    return {"ps": float(np.mean(v)), "std_ps": float(np.std(v, ddof=1)) if len(v) > 1 else None, "n": len(v)}


def pattern_expect(clocks):
    t = lambda c: ((c - clocks[1][0]) % PERIOD) * 8e-9
    return {o + 1: (t(r), t(f)) for o, (r, f) in enumerate(clocks)}


def cmd_taps(b, a):
    """Outputs 1, 3, 4 stepped together against output 2 held at tap 0, then output 2 against
    output 1 held."""
    os.makedirs(a.out, exist_ok=True)
    scope = m.Scope(samples=a.samples)
    expect = pattern_expect(PATTERN_CLOCKS)
    points = []
    try:
        b.set(period=PERIOD)
        b.set_pattern(PATTERN_CLOCKS)
        for moving, still in (((1, 3, 4), 2), ((2,), 1)):
            # the still output keeps its table: its edges are at a clock's start, one fixed tap
            mode = RUN | PATTERN | sum(1 << (3 + o) for o in moving)
            for tap in range(96):
                b.set(tap=tap, mode=mode)
                got, period = edges(scope, a.captures, expect, still)
                points.append({"tap": tap, "outputs": list(moving), **{f"{o}_{e}": stats(got[(o, e)])
                               for o in moving for e in ("rise", "fall")}})
    finally:
        b.set(tap=0, mode=RUN)
        scope.close()
    with open(os.path.join(a.out, "taps.json"), "w") as f:
        json.dump({"image": b.image(), "fast_khz": b.fast_khz, "points": points}, f)
    print("saved", a.out)


def cmd_slots(b, a):
    """The six fast clock edges of a pwm clock: every edge launched from each in turn, by each of
    --taps, against a still output, all in a new order each of --rounds times. Were the fast clock
    even, they would be a sixth of a clock apart."""
    os.makedirs(a.out, exist_ok=True)
    scope = m.Scope(samples=a.samples)
    points = []
    taps = [int(t) for t in a.taps.split(",")]
    rng = np.random.default_rng(2)
    try:
        b.set(period=PERIOD)
        for n in range(a.rounds):
            for moving, still in (((1, 3, 4), 2), ((2,), 1)):
                for i in rng.permutation(6 * len(taps)):
                    slot, tap = int(i) % 6, taps[int(i) // 6]
                    # a third of a 1/256 fast clock into the slot, clear of its limits
                    at = [(r + (slot / 6 + 0.001 if o + 1 in moving else 0), f + (slot / 6 + 0.001 if o + 1 in moving else 0))
                          for o, (r, f) in enumerate(PATTERN_CLOCKS)]
                    b.set_pattern(at)
                    b.set(tap=tap, mode=RUN | PATTERN | sum(1 << (3 + o) for o in moving))
                    expect = {o + 1: tuple(((t - PATTERN_CLOCKS[1][0]) % PERIOD) * 8e-9 for t in at[o]) for o in range(4)}
                    got, _ = edges(scope, a.captures, expect, still)
                    points.append({"round": n, "slot": slot, "tap": tap, "outputs": list(moving),
                                   **{f"{o}_{e}": stats(got[(o, e)]) for o in moving for e in ("rise", "fall")}})
    finally:
        b.set_pattern(PATTERN_CLOCKS)
        b.set(tap=0, mode=RUN)
        scope.close()
    with open(os.path.join(a.out, "slots.json"), "w") as f:
        json.dump({"fast_khz": b.fast_khz, "taps": taps, "points": points}, f)
    print("saved", a.out)
    for k, (taps, err, se) in slot_errors([a.out]).items():
        for t, v in zip(taps, err):
            print(f"output {k[0]} {k[1]}, tap {t:2d}: " + " ".join(f"{x:+6.1f}" for x in v) + f"  ps, +- {se:.1f}")
        print(f"                    all: " + " ".join(f"{x:+6.1f}" for x in err.mean(axis=0)) + f"  ps, +- {se / np.sqrt(len(taps)):.1f}")


def slot_errors(dirs):
    """{(output, edge): (the taps, taps x 6 errors against even slots, each tap's mean 0 (ps), one
    error's standard error)}."""
    d = {}
    for path in dirs:
        for p in json.load(open(os.path.join(path, "slots.json")))["points"]:
            for o in p["outputs"]:
                for e in ("rise", "fall"):
                    d.setdefault((o, e), {}).setdefault(p["tap"], [[] for _ in range(6)])[p["slot"]].append(p[f"{o}_{e}"]["ps"] - p["slot"] * FAST_PS)
    out = {}
    for k in sorted(d):
        taps = sorted(d[k])
        v = np.array([d[k][t] for t in taps])             # taps x 6 x rounds
        v = v - v.mean(axis=1, keepdims=True)
        n = v.shape[2]
        out[k] = (taps, v.mean(axis=2), float(np.sqrt(v.var(axis=2, ddof=1).mean() / n)) if n > 1 else float("nan"))
    return out


def tap_delays(dirs):
    """{(output, edge): 96 delays (ps), sweeps averaged}, from each line's own straight-line tap 0."""
    d = {}
    for path in dirs:
        for p in json.load(open(os.path.join(path, "taps.json")))["points"]:
            for o in p["outputs"]:
                for e in ("rise", "fall"):
                    d.setdefault((o, e), np.zeros((len(dirs), 96)))[dirs.index(path), p["tap"]] = p[f"{o}_{e}"]["ps"]
    out = {}
    for k, v in d.items():
        y = v.mean(axis=0)
        out[k] = y - np.polyfit(np.arange(96), y, 1)[1]
    return out


def image_of(dirs, name):
    """The image the measurements in dirs/name were made on, None if they do not say."""
    images = {json.load(open(os.path.join(d, name))).get("image") for d in dirs}
    if len(images) > 1:
        sys.exit(f"measured on different images: {images}")
    return images.pop()


def cmd_tables(b, a):
    from tap_table import nearest_taps
    d = tap_delays(a.dirs)
    clock_ps = 1e9 / json.load(open(os.path.join(a.dirs[0], "taps.json")))["fast_khz"]
    # one start for all lines, so that no edge is moved against another by the choice
    starts = np.arange(max(v.min() for v in d.values()), min(v.max() for v in d.values()) - clock_ps, 1.0)
    start = float(min(starts, key=lambda s: sum((nearest_taps(v, s, clock_ps)[1] ** 2).mean() for v in d.values())))
    tables = []
    for o in range(1, 5):
        t = {}
        for e in ("rise", "fall"):
            tap, err = nearest_taps(d[(o, e)], start, clock_ps)
            t[e] = tap.tolist()
            slope = np.polyfit(np.arange(96), d[(o, e)], 1)[0]
            r = d[(o, e)] - slope * np.arange(96)
            print(f"output {o} {e}: {slope:.2f} ps a tap, uneven by {r.std():.1f} ps rms; taps {min(tap)} .. {max(tap)}, "
                  f"left {err.std():.1f} rms")
        tables.append(t)
    with open(a.out, "w") as f:
        json.dump({"image": image_of(a.dirs, "taps.json"), "clock_ps": clock_ps, "start_ps": start, "from": a.dirs, "tables": tables}, f)
    print("saved", a.out)


def modulated_expect(phase, dead):
    """Where the modulator puts the edges, seconds from output 2's rise."""
    q = PERIOD * 2048 // 4
    on = [q, 3 * q, q + phase, 3 * q + phase]                # the legs' states: high, low, high, low
    off = [3 * q, q, 3 * q + phase, q + phase]
    zero = on[1] + dead
    t = lambda x: ((x - zero) % (PERIOD * 2048)) * UNIT_PS * 1e-12
    return {o + 1: (t(on[o] + dead), t(off[o])) for o in range(4)}


def cmd_phase(b, a):
    """The phase stepped in a shuffled order; every edge against output 1's rise."""
    os.makedirs(a.out, exist_ok=True)
    if a.tables:
        b.load(json.load(open(a.tables))["tables"])
    start, stop = (int(x) for x in a.codes.split(":"))
    codes = np.arange(start, stop)
    scope = m.Scope(samples=a.samples)
    points = {}
    try:
        b.set(period=PERIOD, deadtime=a.deadtime, mode=RUN)
        for c in np.random.default_rng(1).permutation(codes):
            phase = a.phase + int(c) * a.step
            b.set(phase=phase)
            got, period = edges(scope, a.captures, modulated_expect(phase, a.deadtime), 1)
            points[int(c)] = {"code": int(c), "phase": phase, "phase_ps": phase * UNIT_PS,
                              **{f"{o}_{e}": stats(v) for (o, e), v in got.items()}}
    finally:
        b.set(phase=0)
        scope.close()
    with open(os.path.join(a.out, "phase.json"), "w") as f:
        json.dump({"fast_khz": b.fast_khz, "tables": a.tables, "trims": b.read("trims", 8), "deadtime": a.deadtime, "step": a.step,
                   "points": [points[int(c)] for c in codes]}, f)
    print("saved", a.out)


TRIM_ORDER = [(o, e) for o in range(1, 5) for e in ("rise", "fall")]


def offsets(b, scope, a, points):
    """{(output, edge): (ps from where it is set, against output 1's rise; its standard error)}, the
    mean over phases and dead times, so that every edge is made by many taps and clock slots."""
    d = {k: [] for k in TRIM_ORDER}
    q, full = PERIOD * 2048 // 4, PERIOD * 2048
    for phase, dead in points:
        b.set(phase=phase, deadtime=dead)
        got, _ = edges(scope, a.captures, modulated_expect(phase, dead), 1)
        rise = {1: q + dead, 2: 3 * q + dead, 3: q + phase + dead, 4: 3 * q + phase + dead}
        fall = {1: 3 * q, 2: q, 3: 3 * q + phase, 4: q + phase}
        for o, e in TRIM_ORDER:
            want = (rise if e == "rise" else fall)[o] - rise[1]
            err = np.nanmean(got[(o, e)]) * 1e12 - want * UNIT_PS
            d[(o, e)].append((err + full * UNIT_PS / 2) % (full * UNIT_PS) - full * UNIT_PS / 2)
    if any(not np.isfinite(v).all() for v in d.values()):
        sys.exit("an edge was not found: no trims from this")
    return {k: (float(np.mean(v)), float(np.std(v, ddof=1) / np.sqrt(len(v)))) for k, v in d.items()}


OVERSHOOT_V = 1.0


def loose_grounds(waves):
    """The channels whose signal overshoots like a probe with its ground clip off: 1.25 V and more
    beyond the levels (2026-12-23), 0.4 to 0.7 V with it on. It also reads 0.4 to 0.6 ns late, which
    the trims would take for the output's."""
    out = []
    for ch, v in waves.items():
        low, high = np.percentile(v, [25, 75])
        if max(low - np.min(v), np.max(v) - high) > OVERSHOOT_V:
            out.append(ch)
    return out


def cmd_trims(b, a):
    """Measures the fixed offsets with the trims the board has, corrects the trims so that all edges
    line up with the latest one, and measures again at other phases and dead times. Run it twice
    from zero: the primary's falls never move, each has one tap, and the first trim changes which.
    The scope's own channel and probe skew is in the offsets between outputs."""
    rng = np.random.default_rng(5)
    pick = lambda: [(int(rng.integers(-130000, 130000)), int(rng.integers(20000, 60000))) for _ in range(a.rounds * 3)]
    scope = m.Scope(samples=a.samples)
    try:
        b.set(period=PERIOD, mode=RUN)
        loose = loose_grounds(scope.capture())
        if loose:
            sys.exit(f"channel {', '.join(map(str, loose))} overshoots: is the probe's ground clip on? No trims from this")
        old = b.read("trims", 8)
        before = offsets(b, scope, a, pick())
        trims = [t - before[k][0] / UNIT_PS for k, t in zip(TRIM_ORDER, old)]
        trims = [round(t - min(trims)) for t in trims]
        if max(trims) > 2047:
            sys.exit(f"offsets of more than a clock: {before}")
        b.set_trims(trims)
        after = offsets(b, scope, a, pick())
    finally:
        b.set(phase=0, deadtime=25600)
        scope.close()
    for k, u, t in zip(TRIM_ORDER, old, trims):
        print(f"output {k[0]} {k[1]}: {before[k][0]:7.0f} ps +- {before[k][1]:.0f}, trim {u:4d} -> {t:4d}, then {after[k][0]:+5.0f} ps +- {after[k][1]:.0f}")
    v = {k: x[0] for k, x in after.items()}
    print("dead times off by " + ", ".join(f"{v[(x, 'rise')] - v[(y, 'fall')]:+.0f}" for x, y in ((1, 2), (2, 1), (3, 4), (4, 3))) + " ps")
    with open(a.out, "w") as f:
        json.dump({"image": b.image(), "trims": trims, "trims_before": old, **{n: {f"{o}_{e}": x[(o, e)] for o, e in TRIM_ORDER} for n, x in (("before_ps", before), ("after_ps", after))}}, f, indent=1)
    print("saved", a.out)


def cmd_store(b, a):
    """hrpwm_calibration.c's file, written to the board and loaded from there."""
    if len(a.dirs) != 2:
        sys.exit("store TABLES.json TRIMS.json")
    tables, trims = (json.load(open(f)) for f in a.dirs)
    running = b.image()
    for f, d in zip(a.dirs, (tables, trims)):
        image = d.get("image") or a.image
        if not image:
            sys.exit(f"{f} does not say which image it was measured on: --image CRC")
        if d.get("image") and a.image and d["image"] != a.image:
            sys.exit(f"{f} was measured on image {d['image']}, not {a.image}")
        if image != running:
            sys.exit(f"{f} is image {image}'s, the board runs {running}")
    edges_taps = [o[e] for o in tables["tables"] for e in ("rise", "fall")]
    if any(t != t[:256] * (len(t) // 256) for t in edges_taps):
        sys.exit("a table for each fast clock: the board's file holds one a line and edge")
    edges_taps = [t[:256] for t in edges_taps]
    build = b.get_json("/hrpwm_calibration")["build"]
    data = struct.pack("<4sIII8I", b"HPCL", 1, int(running, 16), build, *trims["trims"]) + b"".join(map(bytes, edges_taps))
    data += struct.pack("<I", zlib.crc32(data))
    if not b.get_json("/files/hrpwm_calibration.bin", "POST", data)["ok"]:
        sys.exit("the board did not take the file")
    r = b.get_json("/hrpwm_calibration", "POST", b"")
    if not r["loaded"]:
        sys.exit(f"stored, but not loaded: {r['state']}")
    print(f"stored and loaded: image {r['image']}, {len(data)} bytes")


def cmd_waves(b, a):
    scope = m.Scope(samples=a.samples)
    try:
        b.set(period=PERIOD, deadtime=a.deadtime, phase=a.phase, mode=RUN)
        tb, waves, period = m.fold(scope.capture(), scope.fs)
    finally:
        scope.close()
    first = m.folded_edges(tb, waves[1])[0][0]
    from plot_linearity import BLUE, GREEN, INK, INK2, ORANGE, PINK, SURFACE, panel, style
    import matplotlib
    matplotlib.use("TkAgg" if a.show else "Agg")
    import matplotlib.pyplot as plt
    style(plt)
    fig, ax = plt.subplots(figsize=(8, 5), dpi=100)
    fig.patch.set_facecolor(SURFACE)
    panel(ax)
    x = (tb - first + 0.05 * period) % period - 0.05 * period
    order = np.argsort(x)
    for i, (name, colour) in enumerate((("primary high", ORANGE), ("primary low", BLUE), ("secondary high", GREEN),
                                        ("secondary low", PINK))):
        ax.plot(x[order] * 1e6, waves[i + 1][order] + (3 - i) * 4.5, color=colour, linewidth=1)
        ax.text(period * 0.953e6, (3 - i) * 4.5 + 1.2, name, color=colour, fontsize=9)
    ax.set_yticks([])
    ax.set_xlim(-0.05 * period * 1e6, period * 1.12e6)
    ax.set_xlabel("time from the primary high side's turn on (us)")
    fig.suptitle("Phase shift modulator: the four gate signals", x=0.065, ha="left", fontsize=13, fontweight="bold", color=INK)
    ax.set_title(f"phase {a.phase * UNIT_PS / 1e3:.1f} ns, dead time {a.deadtime * UNIT_PS / 1e3:.1f} ns, period {period * 1e6:.3f} us",
                 loc="left", fontsize=10, color=INK2)
    fig.tight_layout()
    fig.savefig(a.out, facecolor=SURFACE, dpi=150)
    print("saved", a.out)
    if a.show:
        plt.show()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("info", "taps", "slots", "trims", "tables", "load", "store", "phase", "waves"))
    ap.add_argument("dirs", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--captures", type=int, default=4)
    ap.add_argument("--samples", type=int, default=2 ** 21)
    ap.add_argument("--codes", default="-32:33")
    ap.add_argument("--step", type=int, default=25)
    ap.add_argument("--phase", type=int, default=80000, help="the phase the codes are counted from; waves: the phase")
    ap.add_argument("--deadtime", type=int, default=25600)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--taps", default="32,44,56,68,80,92", help="slots: the taps they are launched by")
    ap.add_argument("--tables")
    ap.add_argument("--image", help="store: the CRC-32 of the image the files were measured on")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    b = None if a.command == "tables" else Board()
    if a.command == "info":
        for n, r in REG.items():
            if n not in ("pattern", "trims", "table_taps"):
                print(f"  {m.BASE + r}  {n:11s} {b.read(n)[0]}")
    elif a.command == "load":
        s = json.load(open(a.dirs[0]))
        if "tables" in s:
            b.load(s["tables"])
        else:
            b.set_trims(s["trims"])
        print("loaded")
    else:
        {"taps": cmd_taps, "slots": cmd_slots, "trims": cmd_trims, "tables": cmd_tables, "store": cmd_store, "phase": cmd_phase, "waves": cmd_waves}[a.command](b, a)


if __name__ == "__main__":
    main()
