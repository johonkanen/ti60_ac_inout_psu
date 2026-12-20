#!/usr/bin/env python3
# Names the pins under the scope probes while pin_id runs: pin i is a square wave with a
# period of 2 * (i + 1) us (pin_map.csv). Reads an .npz from the adp3450 skill's scope.py
# (t, fs, ch1..ch4) and prints, per channel, the period it measured and the pin.
#
#   scope.py cap.png --ch 1:10,2:10,3:10,4:10 --range 10 --fs 10e6 --time 4e-3 --no-show
#   identify.py cap.npz
import csv
import os
import sys

import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
pins = {int(r["period_us"]): r for r in csv.DictReader(open(os.path.join(here, "pin_map.csv")))}

data = np.load(sys.argv[1])
fs = float(data["fs"])
for ch in sorted(k for k in data.files if k.startswith("ch")):
    x = data[ch]
    lo, hi = np.percentile(x, 2), np.percentile(x, 98)
    if hi - lo < 0.5:
        print(f"{ch}: flat at {x.mean():+.2f} V, not a pin_id output")
        continue
    level = (lo + hi) / 2
    rising = np.flatnonzero((x[:-1] < level) & (x[1:] >= level))
    if len(rising) < 3:
        print(f"{ch}: {len(rising)} rising edges, the window is too short")
        continue
    # interpolated crossings, then the mean period over every whole period in the window
    t = (rising + (level - x[rising]) / (x[rising + 1] - x[rising])) / fs
    periods = np.diff(t) * 1e6
    period = (t[-1] - t[0]) / (len(t) - 1) * 1e6
    nearest = int(round(period / 2)) * 2
    pin = pins.get(nearest)
    spread = periods.max() - periods.min()
    if pin is None or abs(period - nearest) > 0.3 or spread > 1.0:
        print(f"{ch}: period {period:.2f} us (spread {spread:.2f} us), {x.min():+.2f}..{x.max():+.2f} V: "
              f"no pin_id pin")
        continue
    name = pin["psu_name"] or "not used by the PSU design"
    print(f"{ch}: {pin['pad']:<11} ball {pin['ball']:<4} {name:<28} "
          f"(period {period:.2f} us, {x.min():+.2f}..{x.max():+.2f} V)")
