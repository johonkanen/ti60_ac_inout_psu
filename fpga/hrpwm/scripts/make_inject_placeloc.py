#!/usr/bin/env python3
"""The injection delay line's hand placement (source/hrpwm/carry_inject_line.vhd) as a .placeloc:

    make_inject_placeloc.py X Y0 LX [PREFIX] > line.placeloc

96 chain cells and the end cell in column X, rows Y0 .. Y0 + 96; launch register k in column LX in
its cell's row, so that every register has the same short way to its cell. X and LX must be
logic columns (186 is block RAM on the Ti60F225). PREFIX: the line's instance path with its
slash (default u_hrpwm/u_line/). The fan-out and select registers are left to the placer.
"""
import sys

x, y0, lx = (int(a) for a in sys.argv[1:4])
p = sys.argv[4] if len(sys.argv) > 4 else "u_hrpwm/u_line/"
print("# the injection delay line, placed by fpga/hrpwm/scripts/make_inject_placeloc.py " + " ".join(sys.argv[1:]))
for k in range(96):
    # synthesis replaces the two end cells by equivalents of its own, named after a neighbour
    cell = "chain[1].u_add__AUX_ADD_CI" if k == 0 else f"chain[{k}].u_add"
    print(f"{p + cell:40s} {x} {y0 + k} 0")
    print(f"{p + f'launch[{k}]~FF':40s} {lx} {y0 + k} 2")
print(f"{p + 'chain[95].u_add__AUX_ADD_CO':40s} {x} {y0 + 96} 0")
