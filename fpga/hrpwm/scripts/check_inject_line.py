"""The injection delay line (source/hrpwm/carry_inject_line.vhd) in a compiled project (efx_py):

    efx_py check_inject_line.py PROJECT.xml OUTFLOW PNR_WORK OUT.json [--prefix P] [--pad PIN]
        [--clock-ps 1250] [--reference REF.json]

Checks that the chain is one column in carry order with no auxiliary adders, and gives each
tap's modelled delay from its launch register's Q to the pad, slow (MAX) and fast (MIN) corner;
tap t is launched at cell N - 1 - t. The registers' clock arrivals, as the timing analysis has
them, are reported and added, so a skewed clock would show. Exit status 1 when the chain is
broken, the taps are not in order, or anything differs from the reference.
"""
import argparse
import json
import re
import sys

from Efx.CompArts import CompArtifacts

ap = argparse.ArgumentParser()
ap.add_argument("project"), ap.add_argument("outflow"), ap.add_argument("work"), ap.add_argument("out")
ap.add_argument("--prefix", default="u_hrpwm/u_line/")
ap.add_argument("--pad", default="hrpwm_b:outpad")
ap.add_argument("--clock-ps", type=float, default=1250)
ap.add_argument("--reference")
a = ap.parse_args()

KIND = CompArtifacts.Timing.AnalysisType
c = CompArtifacts.LoadRouted(a.project, a.outflow, a.work)
pins = {p.GetName(True): p for p in c.netlist.GetPins()}
cells = {x.GetName(): x for x in c.netlist.GetCells()}
chain = {int(m.group(1)): tuple(c.GetCellPlacement(x)) for n, x in cells.items()
         for m in [re.fullmatch(re.escape(a.prefix) + r"chain\[(\d+)\]\.u_add", n)] if m}
# synthesis makes the two end cells its own, named after a neighbour; any other is a broken chain
FIRST, END = a.prefix + "chain[1].u_add__AUX_ADD_CI", a.prefix + "chain[95].u_add__AUX_ADD_CO"
if FIRST in cells:
    chain[0] = tuple(c.GetCellPlacement(cells[FIRST]))
aux = [n for n in cells if n.startswith(a.prefix) and "__AUX" in n and n not in (FIRST, END)]
n = len(chain)
x0, y0 = chain[0][:2]
broken = bool(aux) or any(chain[k][:2] != (x0, y0 + k) for k in chain)


def launch_clock(k, kind):
    """The clock's arrival at launch register k (ps), from any timed path into it."""
    paths = c.timing.GetTimingPaths(to_pin=pins[f"{a.prefix}launch[{k}]~FF:D"], analysis_type=kind)
    return paths[0].capture_clock_path_delay_ps if paths else None


rows = []
for t in range(n):
    k = n - 1 - t
    r = {"tap": t, "cell": k, "place": list(chain[k])}
    for key, kind in (("max_ps", KIND.MAX), ("min_ps", KIND.MIN)):
        d = c.timing.GetDelayPaths(from_pin=pins[f"{a.prefix}launch[{k}]~FF:Q"], to_pin=pins[a.pad],
                                   analysis_type=kind)[0].total_delay_ns   # picoseconds in 2026.2
        clk = launch_clock(k, kind)
        r[key.replace("_ps", "_clock_ps")] = clk
        r[key] = d + (clk or 0)
    rows.append(r)

print(f"line: {n} cells, x {x0}, y {y0} .. {y0 + n - 1}, aux adders {len(aux)}{'  BROKEN' if broken else ''}")
ordered = True
for key in ("max_ps", "min_ps"):
    d = [r[key] for r in rows]
    s = [q - p for p, q in zip(d, d[1:])]
    clk = [r[key.replace("_ps", "_clock_ps")] for r in rows]
    ordered &= min(s) > 0
    fold = sorted((v - d[0]) % a.clock_ps for v in d)
    gaps = [q - p for p, q in zip(fold, fold[1:] + [fold[0] + a.clock_ps])]
    print(f"{key}: {d[0]:.0f} .. {d[-1]:.0f}, span {d[-1] - d[0]:.0f}; steps {min(s):.0f} .. {max(s):.0f}, "
          f"in order {min(s) > 0}; clock arrival {clk[0]} (spread "
          f"{'?' if None in clk else round(max(clk) - min(clk), 1)}); folded on {a.clock_ps:g} ps: largest gap {max(gaps):.0f}")
with open(a.out, "w") as f:
    json.dump({"cells": n, "aux": aux, "taps": rows}, f, indent=1)
differ = 0
if a.reference:
    ref = json.load(open(a.reference))["taps"]
    differ = sum(p["place"] != q["place"] or p["max_ps"] != q["max_ps"] or p["min_ps"] != q["min_ps"]
                 for p, q in zip(ref, rows))
    print(f"against {a.reference}: {differ} taps differ")
sys.exit(1 if broken or differ or not ordered else 0)
