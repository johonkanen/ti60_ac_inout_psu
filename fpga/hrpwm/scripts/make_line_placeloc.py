#!/usr/bin/env python3
"""The carry delay line's hand placement (source/hrpwm/carry_delay_line.vhd) as a .placeloc:

    make_line_placeloc.py X Y0 L1X L2X L3X L4X > hrpwm_lock/hrpwm_line.placeloc

The chain's 96 EFX_ADD cells in column X, rows Y0 .. Y0 + 95 in carry order (a chain must be
assigned whole and in order), its source register (b's level) one row below; the LUT tree in
columns to the side, each LUT beside the rows it collects:
    level 1, LUT i (taps 2i, 2i + 1):         (L1X, Y0 + 2i)
    level 2, LUT j (level 1 LUTs 4j .. 4j+3): (L2X, Y0 + 8j + 3)
    level 3, LUT m (level 2 LUTs 4m .. 4m+3): (L3X, Y0 + 32m + 15)
    level 4 (to the pad):                     (L4X, Y0 + 47)
The columns must be logic (XLR) columns: Ti60F225 has block RAM in column 186 (rows every 20),
for example. Names as Efinity's placer dumps them (dump_placeloc = on): the harness's instance
u_hrpwm, the line's u_line. Every cell gets a tile of its own (sub-block 0; a register 2): the
placer does not pack other logic with assigned cells.
"""
import sys

x, y0, l1x, l2x, l3x, l4x = (int(a) for a in sys.argv[1:7])
p = "u_hrpwm/u_line/"
rows = [("# block name", "x", "y", "subblk")]
rows.append(("u_hrpwm/b_level~FF", x, y0 - 1, 2))
for k in range(96):
    rows.append((p + (f"chain[{k}].first.u_add" if k == 0 else f"chain[{k}].rest.u_add"), x, y0 + k, 0))
for i in range(48):
    rows.append((p + f"l1[{i}].u_lut", l1x, y0 + 2 * i, 0))
for j in range(12):
    rows.append((p + f"l2[{j}].u_lut", l2x, y0 + 8 * j + 3, 0))
for m in range(3):
    rows.append((p + f"l3[{m}].u_lut", l3x, y0 + 32 * m + 15, 0))
rows.append((p + "l4", l4x, y0 + 47, 0))
print("# the carry delay line, hand placed by fpga/hrpwm/scripts/make_line_placeloc.py " + " ".join(sys.argv[1:]))
for r in rows:
    print(f"{r[0]:48s} {r[1]!s:>4} {r[2]!s:>4} {r[3]}")
