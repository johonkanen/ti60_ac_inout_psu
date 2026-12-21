#!/usr/bin/env python3
"""Writes delay_lab.placeloc: the chain's cells (and each tap's sampling register, packed in the
same tile) in one column at x, rows y0 .. y0 + taps - 1 in carry order, the source register one
row below. Usage: make_placeloc.py x y0 [taps] > delay_lab.placeloc
Names as the placer dumps them (outflow/delay_lab.out.placeloc with dump_placeloc = on)."""
import sys

x, y0 = int(sys.argv[1]), int(sys.argv[2])
taps = int(sys.argv[3]) if len(sys.argv) > 3 else 64
print("# block name            x    y  subblk  (make_placeloc.py)")
print(f"source~FF              {x} {y0 - 1} 2")
for k in range(taps):
    name = "chain[0].first.u_add" if k == 0 else f"chain[{k}].rest.u_add"
    print(f"{name:24s} {x} {y0 + k} 0")
    print(f"{'sampled[%d]~FF' % k:24s} {x} {y0 + k} 2")
