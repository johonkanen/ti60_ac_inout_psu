#!/usr/bin/env python3
"""Placement and timing constraints of the fine_edge_outputs' carry delay lines:

    make_fine_edge_constraints.py OUT_DIR [TAPS.json]        (fpga/tsemac_soc/fine_lines)

OUT_DIR/lines.placeloc: every line's 96 cells and its end cell in a column, bottom to top, each
cell's launch register beside it. OUT_DIR/lines.sdc: the tap selects have two pwm clocks to reach
the launch registers; and, with check_fine_edge_lines.py's json of a build made without them, a
maximum delay from every launch register to the pad, which keeps the router from detours
(150 .. 350 ps, a few registers in a line). Those hold for a placement and a way to the pad:
delete them (run without TAPS.json), build and make them again when either changes.

LINES is the place to add an output: its instance, column, first row, launch column, port. The
columns must be logic (not 123 138 165 180 195 DSP; 132 147 156 171 186 201 210 RAM), rows up
to 321, the end near the pad.
"""
import json
import os
import statistics
import sys

LINES = [("u_phase_shift/lines[0].u_output/", 212, 8, 213, "hrpwm_out1"),      # pad (219, 10)
         ("u_phase_shift/lines[1].u_output/", 212, 112, 213, "hrpwm_out2"),    # pad (219, 211)
         ("u_phase_shift/lines[2].u_output/", 212, 216, 213, "hrpwm_out3"),    # pad (219, 256)
         ("u_phase_shift/lines[3].u_output/", 184, 200, 185, "hrpwm_out4")]    # pad (219, 278)
TAPS, CARRY = 96, 21                                     # ps a carry, slow corner
CLOCK_ARRIVAL, CLOCK_TO_Q, UNCERTAINTY, MARGIN = 1844, 113, 110, 40

if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "lines.placeloc"), "w") as f:
        f.write("# the carry delay lines, by fpga/hrpwm/scripts/make_fine_edge_constraints.py\n")
        for p, x, y, lx, _ in LINES:
            for k in range(TAPS):
                # synthesis makes the two end cells its own, named after a neighbour
                cell = "chain[1].u_add__AUX_ADD_CI" if k == 0 else f"chain[{k}].u_add"
                f.write(f"{p + cell:62s} {x} {y + k} 0\n{p + f'launch[{k}]~FF':62s} {lx} {y + k} 2\n")
            f.write(f"{p + f'chain[{TAPS - 1}].u_add__AUX_ADD_CO':62s} {x} {y + TAPS} 0\n")
    with open(os.path.join(out, "lines.sdc"), "w") as f:
        f.write("# the carry delay lines, by fpga/hrpwm/scripts/make_fine_edge_constraints.py\n")
        for p, *_ in LINES:
            for r in ("rise_at", "fall_at"):
                for k in range(TAPS):
                    f.write(f"set_max_delay -from [get_pins {{{p}{r}[{k}]~FF|CLK}}] 14.000\n")
        if len(sys.argv) > 2:
            lines = json.load(open(sys.argv[2]))
            for p, _, _, _, port in LINES:
                taps = lines[p]["taps"]
                base = statistics.median(t["max_ps"] - CARRY * t["tap"] for t in taps) + CLOCK_ARRIVAL + CLOCK_TO_Q + UNCERTAINTY + MARGIN
                f.write(f"set_output_delay -clock hrpwm_fast_clk -max 0 [get_ports {{{port}}}]\n")
                for t in taps:
                    f.write(f"set_max_delay -from [get_pins {{{p}launch[{t['cell']}]~FF|CLK}}] -to [get_ports {{{port}}}] "
                            f"{(base + CARRY * t['tap']) / 1000:.3f}\n")
