"""Freeze the carry delay line of a compiled harness image: its placement (.placeloc) and routing
(.rcf), taken from a build made with these lines in the project's efx_pnr_settings.ini

    dump_placeloc = on
    generate_rcf_template = on

Usage (efx_py, from fpga/tsemac_soc):
    efx_py ../hrpwm/scripts/lock_line.py tsemac_soc_application.xml outflow_application work_pnr_application LOCK_DIR

The frozen cells: the line's EFX_ADD chain, its source (carry_delay_line: u_hrpwm/b_level;
carry_inject_line: every launch register) and every LUT
between the taps and the pad (found by walking back from hrpwm_b:outpad), at the placer's own
coordinates from <outflow>/<project>.out.placeloc. The frozen nets: those whose driver and every
sink are frozen cells or the pad: the source to the chain, the carries, the taps into the tree,
the tree, the tree to the pad. Nets with a free end (the enables, the one-hot selects: static
levels) are left to the router: the Efinity user guide's rule, and a restored net whose free end
has moved fails place and route ("does not exist in the trace file").

Writes LOCK_DIR/hrpwm_line.placeloc, hrpwm_line.rcf, and copies of the reference routing traces
and the placer keep-out file (also as .xz, the copy for git) (outflow is overwritten on every compile), then prints the lines
for efx_pnr_settings.ini.
"""
import os
import re
import shutil
import sys

from Efx.CompArts import CompArtifacts

project, outflow, work, lock_dir = sys.argv[1:5]
name = os.path.splitext(os.path.basename(project))[0]
PREFIX = "u_hrpwm/u_line/"
SOURCE_CELL = "u_hrpwm/b_level~FF"
PAD = "hrpwm_b:outpad"
LOGIC = ("EFX_LUT4", "EFX_COMB4")
# the injection line's two end cells, which synthesis replaces by its own (carry_inject_line.vhd)
INJECT_ENDS = (PREFIX + "chain[1].u_add__AUX_ADD_CI", PREFIX + "chain[95].u_add__AUX_ADD_CO")

c = CompArtifacts.LoadRouted(project, outflow, work)
netlist = c.netlist
pins = {p.GetName(True): p for p in netlist.GetPins()}

frozen = set()
for cell in netlist.GetCells():
    if cell.GetName().startswith(PREFIX) and cell.GetType().GetName() == "EFX_ADD":
        if "__AUX" in cell.GetName() and cell.GetName() not in INJECT_ENDS:
            sys.exit(f"the chain is broken ({cell.GetName()}): fix it before freezing it")
        frozen.add(cell.GetName())
# the line's source: the injection line's launch registers, else the tapped line's one register
launch = {x.GetName() for x in netlist.GetCells() if re.fullmatch(re.escape(PREFIX) + r"launch\[\d+\]~FF", x.GetName())}
sources = launch or {SOURCE_CELL}
frozen |= sources
chain_cells = set(frozen)

# the tree: back from the pad through logic cells, stopping at the chain and at registers
tree = set()
todo = [pins[PAD].GetNet().GetDriverCell()]
while todo:
    cell = todo.pop()
    if cell is None or cell.GetName() in tree or cell.GetName() in chain_cells:
        continue
    if cell.GetType().GetName() not in LOGIC:
        continue
    tree.add(cell.GetName())
    for port in cell.GetInputPorts():
        for pin in ([port] if hasattr(port, "GetNet") else []):
            net = pin.GetNet()
            if net is not None:
                todo.append(net.GetDriverCell())
if not tree:
    # GetInputPorts may give ports, not pins: walk the netlist's pins of the cell instead
    pass
frozen |= tree


def cell_pins(cell_name):
    return [p for n, p in pins.items() if n.startswith(cell_name + ":")]


if not tree:
    todo = [pins[PAD].GetNet().GetDriverCell()]
    while todo:
        cell = todo.pop()
        if cell is None or cell.GetName() in tree or cell.GetName() in chain_cells:
            continue
        if cell.GetType().GetName() not in LOGIC:
            continue
        tree.add(cell.GetName())
        for pin in cell_pins(cell.GetName()):
            if pin.IsSink() and pin.GetNet() is not None:
                todo.append(pin.GetNet().GetDriverCell())
    frozen |= tree

# placement: the placer's own lines for the frozen cells
dump = os.path.join(outflow, name + ".out.placeloc")
placed = {}
with open(dump) as f:
    for line in f:
        parts = line.split("#")[0].split()
        if len(parts) == 4 and parts[0] in frozen:
            placed[parts[0]] = parts[1:]
missing = frozen - set(placed)
if missing:
    sys.exit(f"not in {dump}: {sorted(missing)[:5]}")

os.makedirs(lock_dir, exist_ok=True)
with open(os.path.join(lock_dir, "hrpwm_line.placeloc"), "w") as f:
    f.write("# the carry delay line, frozen by fpga/hrpwm/scripts/lock_line.py from " + dump + "\n")
    f.write(f"# {len(chain_cells) - len(sources)} chain cells, {len(sources)} source registers, {len(tree)} tree LUTs\n")
    for cell in sorted(placed, key=lambda n: (placed[n][0], int(placed[n][1]), placed[n][2])):
        f.write(f"{cell:56s} {placed[cell][0]:>4s} {placed[cell][1]:>4s} {placed[cell][2]}\n")

# routing: nets whose ends are all frozen (or the pad), as named in the rcf template
template = os.path.join(outflow, name + ".rcf.template")
available = set()
with open(template) as f:
    for line in f:
        m = re.match(r"\s*restoreNetFromTraceFile\s+(\S+)", line)
        if m:
            available.add(m.group(1))
locked = []
for net in netlist.GetNets():
    ends = [t for t in net.GetTerminals()]
    if not ends:
        continue
    ok = True
    for t in ends:
        if t.GetName(True) == PAD:
            continue
        if t.GetCell() is None or t.GetCell().GetName() not in frozen:
            ok = False
            break
    # a synthesis-made name (n82639) is another net after the next change to the design: skipped, and
    # said, unless it is a carry, whose wire is dedicated and has no other way to go
    if ok and re.fullmatch(r"n\d+", net.GetName()):
        if not any(t.IsCarry() for t in ends):
            print(f"not locked, synthesis-made name: {net.GetName()} ({', '.join(t.GetName(True) for t in ends[:3])})")
        continue
    if ok and net.GetName() in available:
        locked.append(net.GetName())

traces = os.path.join(lock_dir, "hrpwm_line.troutingtraces")
keepout = os.path.join(lock_dir, "hrpwm_line.placer_keepout")
shutil.copy(os.path.join(outflow, name + ".rcf_reference.troutingtraces"), traces)
shutil.copy(os.path.join(outflow, name + ".placer_keepout"), keepout)
# for git: the keep-out compresses ~9x (build.sh unpacks it); the traces are packed already
import lzma
with open(keepout, "rb") as src, lzma.open(keepout + ".xz", "wb", preset=9) as dst:
    shutil.copyfileobj(src, dst)
with open(os.path.join(lock_dir, "hrpwm_line.rcf"), "w") as f:
    f.write("# the carry delay line's nets, frozen by fpga/hrpwm/scripts/lock_line.py: those whose\n"
            "# driver and sinks are all in hrpwm_line.placeloc (or the pad)\n")
    f.write(f"routeTraceFile {traces}\n")
    for net in sorted(locked):
        f.write(f"restoreNetFromTraceFile {net}\n")

print(f"{len(placed)} cells ({len(chain_cells) - len(sources)} chain, {len(sources)} source, {len(tree)} tree), {len(locked)} nets")
print("efx_pnr_settings.ini:")
print(f"loc_assignment = {os.path.join(lock_dir, 'hrpwm_line.placeloc')}")
print(f"rcf_file = {os.path.join(lock_dir, 'hrpwm_line.rcf')}")
print(f"placer_keepout_file = {keepout}")
