"""The delay line lab's taps from a compiled project (efx_py taps.py delay_lab.xml [out.json]):
each tap's delay from the source register's Q to the tap's sampling register's D, as the
slow-corner (MAX) and fast-corner (MIN) analyses give it, the step from tap to tap, and where
each chain cell was placed. A chain that is not one column of EFX_ADD cells in carry order, or
has auxiliary adders in it (__AUX_ADD), is reported as broken."""
import json
import re
import sys

from Efx.CompArts import CompArtifacts

prj = sys.argv[1] if len(sys.argv) > 1 else "delay_lab.xml"
out = sys.argv[2] if len(sys.argv) > 2 else None
c = CompArtifacts.LoadRouted(prj)
netlist = c.netlist

pins = {p.GetName(True): p for p in netlist.GetPins()}
cells = list(netlist.GetCells())

chain = {}
aux = []
for cell in cells:
    if cell.GetType().GetName() != "EFX_ADD":
        continue
    m = re.match(r"chain\[(\d+)\]", cell.GetName())
    if not m:
        continue
    if "__AUX" in cell.GetName():
        aux.append(cell.GetName())
    else:
        chain[int(m.group(1))] = c.GetCellPlacement(cell)

source_q = next(name for name in pins if re.match(r"source~FF.*:Q$", name))
taps = sorted(int(m.group(1)) for name in pins for m in [re.match(r"sampled\[(\d+)\]~FF.*:D$", name)] if m)


def delay(from_name, to_name, kind):
    paths = c.timing.GetTimingPaths(from_pin=pins[from_name], to_pin=pins[to_name], analysis_type=kind)
    if not paths:
        return None
    nodes = list(paths[0].GetDataNodes())
    return (nodes[-1].cumulative_delay_ps - nodes[0].cumulative_delay_ps) if nodes else None


rows = []
for k in taps:
    d_name = next(name for name in pins if re.match(rf"sampled\[{k}\]~FF.*:D$", name))
    rows.append({"tap": k, "max_ps": delay(source_q, d_name, CompArtifacts.Timing.AnalysisType.MAX),
                 "min_ps": delay(source_q, d_name, CompArtifacts.Timing.AnalysisType.MIN),
                 "place": list(chain.get(k, ()))})

xs = {p[0] for p in chain.values()}
ordered = all(chain[k][1] == chain[0][1] + k for k in chain) and len(xs) == 1
print(f"chain: {len(chain)} cells, columns {sorted(xs)}, "
      f"{'one column in carry order' if ordered else 'NOT one ordered column'}, aux adders {len(aux)}")
prev = None
for r in rows:
    step = "" if prev is None or r["max_ps"] is None else f"{r['max_ps'] - prev['max_ps']:+6.0f}"
    print(f"tap {r['tap']:3d}  max {r['max_ps']:7.0f} ps  min {r['min_ps']:7.0f} ps  step(max) {step:>6s}  at {r['place']}")
    prev = r
if out:
    with open(out, "w") as f:
        json.dump({"chain_cells": len(chain), "columns": sorted(xs), "ordered": ordered, "aux": aux,
                   "taps": rows}, f, indent=1)
