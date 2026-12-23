"""Every fine_edge_output's carry delay line in a compiled project (efx_py), as
check_inject_line.py for one line:

    efx_py check_fine_edge_lines.py PROJECT.xml OUTFLOW PNR_WORK OUT.json [REFERENCE.json]

For each line of make_fine_edge_constraints.py: one column in carry order without auxiliary
adders inside, and each tap's modelled delay from its launch register to the pad. Exit status 1 when a chain is broken, its taps are not in order, or, with a reference,
a line's steps differ (the way to the pad may). A query takes a second or so with the per-tap
limits in place: check_fine_edge_lines.sh runs the lines side by side (LINE=n: that one only).
"""
import json
import os
import re
import sys

from Efx.CompArts import CompArtifacts

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_fine_edge_constraints import LINES

project, outflow, work, out = sys.argv[1:5]
reference = json.load(open(sys.argv[5])) if len(sys.argv) > 5 else None
KIND = CompArtifacts.Timing.AnalysisType
c = CompArtifacts.LoadRouted(project, outflow, work)
pins = {p.GetName(True): p for p in c.netlist.GetPins()}
cells = {x.GetName(): x for x in c.netlist.GetCells()}
bad, result = False, {}
if "LINE" in os.environ:
    LINES = LINES[int(os.environ["LINE"]):][:1]
for prefix, _, _, _, port in LINES:
    chain = {int(m.group(1)): tuple(c.GetCellPlacement(x)) for n, x in cells.items()
             for m in [re.fullmatch(re.escape(prefix) + r"chain\[(\d+)\]\.u_add", n)] if m}
    ends = (prefix + "chain[1].u_add__AUX_ADD_CI", prefix + "chain[95].u_add__AUX_ADD_CO")
    if ends[0] in cells:
        chain[0] = tuple(c.GetCellPlacement(cells[ends[0]]))
    aux = [n for n in cells if n.startswith(prefix) and "__AUX" in n and "chain" in n and n not in ends]
    n = len(chain)
    if n != 96:
        print(f"{port}: {n} cells: BROKEN"); bad = True
        continue
    x0, y0 = chain[0][:2]
    broken = bool(aux) or any(chain[k][:2] != (x0, y0 + k) for k in chain)
    rows = []
    for t in range(n):
        k = n - 1 - t
        r = {"tap": t, "cell": k}
        # the fast corner at the ends only: each query takes a good part of a second
        for key, kind in (("max_ps", KIND.MAX),) + ((("min_ps", KIND.MIN),) if t in (0, n - 1) else ()):
            r[key] = c.timing.GetDelayPaths(from_pin=pins[f"{prefix}launch[{k}]~FF:Q"], to_pin=pins[port + ":outpad"],
                                            analysis_type=kind)[0].total_delay_ns    # picoseconds in 2026.2
        rows.append(r)
    result[prefix] = {"port": port, "x": x0, "y": y0, "taps": rows}
    d = [r["max_ps"] for r in rows]
    s = [round(q - p) for p, q in zip(d, d[1:])]
    same = ""
    if reference:
        e = [r["max_ps"] for r in reference[prefix]["taps"]]
        same = "; steps as the reference's" if s == [round(q - p) for p, q in zip(e, e[1:])] else "; STEPS DIFFER from the reference"
        bad |= "DIFFER" in same
    bad |= broken or min(s) <= 0
    fast = [r["min_ps"] for r in rows if "min_ps" in r]
    print(f"{port}: x {x0}, y {y0} .. {y0 + n - 1}{'  BROKEN' if broken else ''}; to the pad {d[0]:.0f} ps + {d[-1] - d[0]:.0f} "
          f"(fast {fast[-1] - fast[0]:.0f}); steps {min(s)} .. {max(s)}, {sum(v != 21 for v in s)} not 21{same}")
with open(out, "w") as f:
    json.dump(result, f, indent=1)
sys.exit(1 if bad else 0)
