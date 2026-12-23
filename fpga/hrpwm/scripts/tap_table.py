#!/usr/bin/env python3
"""The delay line's calibration table: for each 1/256 of a fast clock, the tap whose measured delay is
nearest, for the rise and the fall (hrpwm_harness registers 20 .. 22, mode 2).

    tap_table.py OUT.json SWEEP_DIR [SWEEP_DIR ...]      from measure.py's tap sweeps, averaged

The line is longer than a clock, so the table may start anywhere on it: the start (one for both
edges, so that the pulse width gets no offset from it) is the one with the smallest rms error. Prints
what the table should leave of the taps' unevenness, as measured: the sweep's own noise is
extra. measure.py sweep --what pwm --table OUT.json loads and measures it.
"""
import json
import os
import sys

import numpy as np

FRACTIONS = np.arange(256)


def nearest_taps(delay, start, clock_ps):
    """The tap nearest start + f / 256 clock for every f, and its error (ps)."""
    want = start + FRACTIONS * clock_ps / 256
    tap = np.abs(delay[None, :] - want[:, None]).argmin(axis=1)
    return tap, delay[tap] - want


def make(sweeps):
    clock_ps = 1e9 / sweeps[0]["build"]["fast_khz"]
    delay = {}
    for e in ("rise", "fall"):
        d = np.mean([[p[f"b_{e}"]["mean_ns"] * 1e3 for p in s["points"]] for s in sweeps], axis=0)
        # from the straight line's own tap 0, not the measured one, which is off by its unevenness
        delay[e] = d - np.polyfit(np.arange(len(d)), d, 1)[1]
    last = min(d.max() for d in delay.values()) - clock_ps
    starts = np.arange(max(d.min() for d in delay.values()), last, 1.0)
    cost = [sum((nearest_taps(d, s, clock_ps)[1] ** 2).mean() for d in delay.values()) for s in starts]
    start = float(starts[int(np.argmin(cost))])
    table = {"clock_ps": clock_ps, "start_ps": start}
    for e, d in delay.items():
        tap, err = nearest_taps(d, start, clock_ps)
        table[e] = tap.tolist()
        print(f"{e}: taps {tap.min()} .. {tap.max()}, {len(set(tap.tolist()))} used; error left {err.min():+.0f} .. "
              f"{err.max():+.0f} ps, {err.std():.1f} rms")
    return table


if __name__ == "__main__":
    out, dirs = sys.argv[1], sys.argv[2:]
    t = make([json.load(open(os.path.join(d, "sweep.json"))) for d in dirs])
    t["from"] = dirs
    with open(out, "w") as f:
        json.dump(t, f)
    print(f"starts {t['start_ps']:.0f} ps into the line; {out}")
