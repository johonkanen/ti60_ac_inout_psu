"""The carry delay line in a compiled harness image, from Efinity's compilation results (efx_py):

    efx_py check_line.py PROJECT.xml OUTFLOW_DIR PNR_WORK_DIR [out.json] [--reference ref.json]

For example, from fpga/tsemac_soc after build.sh:
    efx_py ../hrpwm/scripts/check_line.py tsemac_soc_application.xml outflow_application work_pnr_application

Reports whether the line is still one carry chain (every chain cell an EFX_ADD in one column, in
carry order, no __AUX_ADD cells, which place and route inserts when a carry has to come through
general routing), where it is, and each tap's propagation delay from the line's source register
(u_hrpwm/b_level) through the tap's sum output to the pad (hrpwm_b), slow (MAX) and fast (MIN)
analysis. With --reference, the differences from an earlier build's json: a locked line
(.placeloc + .rcf) must not move by a picosecond. Exit status 1 when the chain is broken or,
with a reference, anything moved.
"""
import json
import re
import sys

from Efx.CompArts import CompArtifacts

args = [a for a in sys.argv[1:] if not a.startswith("--")]
reference = None
if "--reference" in sys.argv:
    reference = sys.argv[sys.argv.index("--reference") + 1]
    args = [a for a in args if a != reference]
project, outflow, work = args[:3]
out = args[3] if len(args) > 3 else None

PREFIX = "u_hrpwm/u_line/"
SOURCE = "u_hrpwm/b_level~FF:Q"
PAD = "hrpwm_b:outpad"

c = CompArtifacts.LoadRouted(project, outflow, work)
netlist = c.netlist
pins = {p.GetName(True): p for p in netlist.GetPins()}

chain, aux = {}, []
for cell in netlist.GetCells():
    name = cell.GetName()
    if not name.startswith(PREFIX) or cell.GetType().GetName() != "EFX_ADD":
        continue
    if "__AUX" in name:
        aux.append(name)
        continue
    k = int(re.search(r"chain\[(\d+)\]", name).group(1))
    chain[k] = (name, tuple(c.GetCellPlacement(cell)))

taps = sorted(chain)
columns = sorted({p[0] for _, p in chain.values()})
ordered = len(columns) == 1 and all(chain[k][1][1] == chain[taps[0]][1][1] + k - taps[0] for k in taps)
broken = bool(aux) or not ordered or taps != list(range(len(taps)))


def tap_delay(k, kind):
    o = pins.get(chain[k][0] + ":O")
    if o is None:
        return None
    paths = c.timing.GetDelayPaths(from_pin=pins[SOURCE], to_pin=pins[PAD], through=[o], analysis_type=kind)
    # total_delay_ns holds picoseconds in Efinity 2026.2, whatever its name says
    return round(paths[0].total_delay_ns, 1) if paths else None


rows = []
for k in taps:
    rows.append({"tap": k, "place": list(chain[k][1]),
                 "max_ps": tap_delay(k, CompArtifacts.Timing.AnalysisType.MAX),
                 "min_ps": tap_delay(k, CompArtifacts.Timing.AnalysisType.MIN)})

print(f"line: {len(chain)} cells, column(s) {columns}, y {chain[taps[0]][1][1]} .. {chain[taps[-1]][1][1]}, "
      f"{'one column in carry order' if ordered else 'NOT one ordered column'}, aux adders {len(aux)}"
      f"{'  BROKEN' if broken else ''}")
prev = None
for r in rows:
    step = ""
    if prev and r["max_ps"] is not None and prev["max_ps"] is not None:
        step = f"{r['max_ps'] - prev['max_ps']:+7.1f}"
    print(f"tap {r['tap']:3d} at {r['place']}  max {r['max_ps']} ps  min {r['min_ps']} ps  step(max) {step}")
    prev = r

result = {"cells": len(chain), "columns": columns, "ordered": ordered, "aux": aux, "taps": rows}
if out:
    with open(out, "w") as f:
        json.dump(result, f, indent=1)

moved = False
if reference:
    with open(reference) as f:
        ref = json.load(f)
    by_tap = {r["tap"]: r for r in ref["taps"]}
    diffs = []
    for r in rows:
        q = by_tap.get(r["tap"])
        if q is None or q["place"] != r["place"] or q["max_ps"] != r["max_ps"] or q["min_ps"] != r["min_ps"]:
            diffs.append((r["tap"], q and q["place"], r["place"], q and q["max_ps"], r["max_ps"]))
    moved = bool(diffs)
    print(f"against {reference}: {len(diffs)} taps differ" + "".join(f"\n  tap {d[0]}: {d[1]} -> {d[2]}, "
                                                                      f"{d[3]} -> {d[4]} ps" for d in diffs[:10]))
sys.exit(1 if broken or moved else 0)
