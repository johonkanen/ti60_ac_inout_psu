#!/usr/bin/env python3
"""The delay lines measured inside the FPGA (source/hrpwm/fine_edge_meter.vhd), no scope needed:

    measure_inside.py taps [--samples N] [--sweeps 2] --out DIR     every line's rises and falls, tap by tap
    measure_inside.py slots [--samples N] [--sweeps 4] [--tap 40]   the scale: an edge moved by whole
                                                    fast clocks, against the still reference
    measure_inside.py noise [--samples N] [--n 20]  one setting again and again
    measure_inside.py compare DIR SCOPE_DIR [SCOPE_DIR ...]         with measure_phase_shift.py taps
    measure_inside.py tables DIR [DIR ...] [--phase PHASE_DIR ... | --slots SCOPE_SLOTS_DIR ...] --out FILE.json
                                                    their mean's calibration tables (measure_phase_shift.py load)

All four outputs repeat a short pattern, each edge by the manual tap; the internal oscillator
(10 MHz) samples. Delays in ps after each line's marker; a constant is in them, a line's own, the
differences between taps are the line's. The outputs switch at 12.5 MHz: control board out of
the baseboard.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves it out
import measure_phase_shift as q  # noqa: E402

KEYS = [(o, e) for o in range(1, 5) for e in ("rise", "fall")]
METER = {"samples": 36, "mode": 37, "busy": 38, "reference": 39, "counts": 40}


class Inside(q.Board):
    period = 12          # pwm clocks: the least noise with this oscillator (11 and 19: four times as much)

    def __init__(self):
        super().__init__()
        q.REG.update(meter=36, meter_busy=38, meter_counts=40)

    def pattern(self, rise=0.0, fall=5.0):
        """All outputs alike, rise and fall in pwm clocks."""
        self.set_pattern([(rise, fall)] * 4)

    def __enter__(self):
        self.kept = self.read("period", 5)
        self.set(period=self.period, mode=q.RUN | q.PATTERN | 0xf0)
        self.pattern()
        return self

    def __exit__(self, *_):
        self.post(METER["mode"], 0)
        self.set_pattern(q.PATTERN_CLOCKS)
        for r, v in enumerate(self.kept):
            self.post(r, v)

    def measure(self, samples):
        """The eight delays, ps."""
        self.post(METER["samples"], samples)
        time.sleep(samples / 10e6)
        end = time.time() + 5 + samples / 10e6
        while self.read("meter_busy")[0]:
            if time.time() > end:
                sys.exit("the meter does not finish: no sample clock?")
            time.sleep(0.01)
        return np.array(self.read("meter_counts", 8)) / samples * self.period * 8000


def lines(points):
    """taps.json's points to {key: sweeps x 96}."""
    a = np.array(points)                                  # sweeps x taps x 8
    return {k: a[:, :, i] for i, k in enumerate(KEYS)}


def cmd_taps(a):
    os.makedirs(a.out, exist_ok=True)
    data = np.zeros((a.sweeps, 96, 8))
    t = time.time()
    with Inside() as b:
        for s in range(a.sweeps):
            for tap in np.random.default_rng(s).permutation(96):
                b.set(tap=int(tap))
                data[s, tap] = b.measure(a.samples)
    with open(os.path.join(a.out, "inside.json"), "w") as f:
        json.dump({"image": b.image(), "samples": a.samples, "period": Inside.period, "seconds": round(time.time() - t), "delays_ps": data.round(3).tolist()}, f)
    report(data)
    print(f"{time.time() - t:.0f} s, saved {a.out}")


def report(data):
    x = np.arange(96)
    for k, v in lines(data).items():
        m = v.mean(axis=0)
        slope, base = np.polyfit(x, m, 1)
        r = m - slope * x - base
        d = (v - v.mean(axis=1, keepdims=True))
        noise = np.sqrt((d - d.mean(axis=0)).var(axis=0, ddof=1).mean() / len(v)) if len(v) > 1 else float("nan")
        print(f"output {k[0]} {k[1]}: {slope:.2f} ps a tap, tap 0 at {base:.0f}, uneven {r.std():.1f} rms, noise {noise:.1f}; "
              f"steps {np.diff(m).min():.0f} .. {np.diff(m).max():.0f}")


def cmd_slots(a):
    got = np.zeros((a.sweeps, 6, 8))
    with Inside() as b:
        b.set(tap=a.tap)
        # the reference high for a few clocks before the line's rise and still high at it
        b.post(METER["mode"], 1)
        # where the edges are against the reference's clocks: the pair with the shortest delays
        best = None
        for hi in range(b.period):
            b.post(METER["reference"], hi | (hi + 5) % b.period << 16)
            v = b.measure(200000)
            if v.min() > 500 and (best is None or v.max() < best[0]):
                best = (v.max(), hi)
        hi = best[1]
        b.post(METER["reference"], hi | (hi + 5) % b.period << 16)
        for s in range(a.sweeps):
            for slot in np.random.default_rng(s).permutation(6):
                at = slot / 6 + 0.001
                b.pattern(at, 5 + at)
                got[s, slot] = b.measure(a.samples)
    ideal = np.arange(6) * 8000 / 6
    for i, k in enumerate(KEYS):
        v = got[:, :, i] - ideal
        v -= v.mean(axis=1, keepdims=True)
        slope = np.polyfit(ideal, got[:, :, i].mean(axis=0), 1)[0]
        se = np.sqrt(v.var(axis=0, ddof=1).mean() / a.sweeps) if a.sweeps > 1 else float("nan")
        print(f"output {k[0]} {k[1]}: scale {slope:.4f}, slots off by " + " ".join(f"{x:+5.1f}" for x in v.mean(axis=0)) + f" ps, +-{se:.1f}")
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "inside_slots.json"), "w") as f:
            json.dump({"samples": a.samples, "tap": a.tap, "delays_ps": got.round(3).tolist()}, f)


def cmd_noise(a):
    with Inside() as b:
        b.set(tap=a.tap)
        v = np.array([b.measure(a.samples) for _ in range(a.n)])
    for i, k in enumerate(KEYS):
        w = np.sqrt(v[:, i].mean() * b.period * 8000 / a.samples)
        print(f"output {k[0]} {k[1]}: {v[:, i].mean():.1f} ps, {v[:, i].std(ddof=1):.2f} rms (random sampling: {w:.2f}), "
              f"first half to second {v[a.n // 2:, i].mean() - v[:a.n // 2, i].mean():+.2f}")


def unevenness(m):
    x = np.arange(96)
    return m - np.polyval(np.polyfit(x, m, 1), x)


def cmd_compare(a):
    mine = lines(json.load(open(os.path.join(a.dirs[0], "inside.json")))["delays_ps"])
    for k in KEYS:
        scope = []
        for d in a.dirs[1:]:
            p = {p["tap"]: p[f"{k[0]}_{k[1]}"]["ps"] for p in json.load(open(os.path.join(d, "taps.json")))["points"] if k[0] in p["outputs"]}
            scope.append(unevenness(np.array([p[t] for t in range(96)])))
        s, r = np.mean(scope, axis=0), unevenness(mine[k].mean(axis=0))
        noise = np.std(scope[0] - scope[1]) / 2 if len(scope) == 2 else float("nan")
        print(f"output {k[0]} {k[1]}: correlation {np.corrcoef(s, r)[0, 1]:.2f}; scope {s.std():.1f} rms, inside {r.std():.1f}, "
              f"difference {np.std(s - r):.1f}, of which the scope's noise {noise:.1f}")


def phase_slot_errors(dirs, delays):
    """{(output, edge): the 6 fast clocks' errors (ps, mean 0)} from measure_phase_shift.py phase runs:
    what is left of the secondary's edges after the taps' own delays, by the fast clock they were
    in. The primary's edges do not move in them: it gets the secondary's mean. As the modulator
    runs, not as cmd_slots' pattern does: the errors depend on what the outputs are doing."""
    quarter = q.PERIOD * 2048 // 4
    left = {k: [[] for _ in range(6)] for k in KEYS if k[0] > 2}
    for path in dirs:
        s = json.load(open(os.path.join(path, "phase.json")))
        if not s["tables"]:
            sys.exit(f"{path}: not known by which tables")
        tables, trims = json.load(open(s["tables"]))["tables"], s.get("trims", [0] * 8)
        phase, dead = np.array([p["phase"] for p in s["points"]]), s["deadtime"]
        at = {(3, "rise"): quarter + dead, (3, "fall"): 3 * quarter, (4, "rise"): 3 * quarter + dead, (4, "fall"): quarter}
        for k in left:
            period = q.PERIOD * 8000.0
            err = np.array([p[f"{k[0]}_{k[1]}"]["ps"] for p in s["points"]]) - phase * q.UNIT_PS
            err = (err - err[0] + period / 2) % period
            six = (at[k] + phase + trims[KEYS.index(k)]) % 2048 * 6
            slot, within = six // 2048, six % 2048
            taps = np.array(tables[k[0] - 1][k[1]])
            taps = np.tile(taps, 6) if len(taps) == 256 else taps
            rest = err - (delays[k][taps[slot * 256 + within // 8]] - within / 2048 * q.FAST_PS)
            for z in range(6):
                left[k][z] += list((rest - rest.mean())[slot == z])
    if any(len(v) < 8 for x in left.values() for v in x):
        sys.exit("too few phases in some of the fast clocks: --codes=-41:41 goes through all")
    out = {k: np.array([np.mean(v) for v in x]) for k, x in left.items()}
    out = {k: v - v.mean() for k, v in out.items()}
    for e in ("rise", "fall"):
        out[(1, e)] = out[(2, e)] = (out[(3, e)] + out[(4, e)]) / 2
    return out


def cmd_tables(a):
    from tap_table import nearest_taps
    d = {}
    runs = [lines(json.load(open(os.path.join(p, "inside.json")))["delays_ps"]) for p in a.dirs]
    for k in KEYS:
        m = np.mean([r[k].mean(axis=0) for r in runs], axis=0)
        d[k] = m - np.polyfit(np.arange(96), m, 1)[1]
    late = {k: np.zeros((6, 96)) for k in KEYS}           # how late each fast clock's edges are, ps
    if a.slots:
        # one error a fast clock: over the taps they differ by hardly more than the scope's noise
        for k, (_, err, _) in q.slot_errors(a.slots).items():
            late[k] += err.mean(axis=0)[:, None]
    if a.phase:
        for k, err in phase_slot_errors(a.phase, d).items():
            print(f"output {k[0]} {k[1]}: fast clocks late by " + " ".join(f"{x:+5.1f}" for x in err) + " ps")
            late[k] += err[:, None]
    lines_in = {k: [d[k] + e for e in late[k]] for k in KEYS}     # the line as each fast clock sees it
    every = [v for k in KEYS for v in lines_in[k]]
    starts = np.arange(max(v.min() for v in every), min(v.max() for v in every) - q.FAST_PS, 1.0)
    start = float(min(starts, key=lambda s: sum((nearest_taps(v, s, q.FAST_PS)[1] ** 2).mean() for v in every)))
    tables = []
    for o in range(1, 5):
        t = {}
        for e in ("rise", "fall"):
            got = [nearest_taps(v, start, q.FAST_PS) for v in lines_in[(o, e)]]
            tap, err = np.concatenate([g[0] for g in got]), np.concatenate([g[1] for g in got])
            t[e] = tap.tolist()
            print(f"output {o} {e}: taps {min(tap)} .. {max(tap)}, left {err.std():.1f} rms, {err.min():.0f} .. {err.max():.0f}")
        tables.append(t)
    with open(a.out, "w") as f:
        json.dump({"image": q.image_of(a.dirs, "inside.json"), "clock_ps": q.FAST_PS, "start_ps": start, "from": a.dirs, "slots": a.slots, "phase": a.phase, "tables": tables}, f)
    print("saved", a.out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("taps", "slots", "noise", "compare", "tables"))
    ap.add_argument("dirs", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--phase", nargs="+", help="tables: measure_phase_shift.py phase runs' directories, a table for each fast clock (or --slots)")
    ap.add_argument("--slots", nargs="+", help="tables: measure_phase_shift.py slots' directories, a table for each fast clock")
    ap.add_argument("--samples", type=int, default=2_000_000)
    ap.add_argument("--sweeps", type=int, default=2)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--tap", type=int, default=40)
    ap.add_argument("--period", type=int, default=Inside.period, help="the pattern's, pwm clocks, 10 or more")
    a = ap.parse_args()
    Inside.period = a.period
    if a.phase and a.slots:
        ap.error("--phase or --slots, not both")
    globals()["cmd_" + a.command](a)
