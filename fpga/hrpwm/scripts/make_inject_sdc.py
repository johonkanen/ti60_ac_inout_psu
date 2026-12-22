#!/usr/bin/env python3
"""Constraints that keep every launch register of the injection delay line on its short route:

    make_inject_sdc.py TAPS.json [MARGIN_PS] > hrpwm_inject/line.sdc

Without them the router sends a few registers to their cells by detours of 150 .. 350 ps, since
nothing asks for less. Each register gets a maximum delay to the pad of its own: the line the
undetoured taps lie on (the median of delay - carries, from check_inject_line.py's json of a
build without these constraints) plus MARGIN_PS (default 40; a detour is far more). The delays
hold for one placement and one way from the chain's end to the pad: make them again when
either changes. build.sh adds the file to the project's constraints.
"""
import json
import statistics
import sys

taps = json.load(open(sys.argv[1]))["taps"]
margin = float(sys.argv[2]) if len(sys.argv) > 2 else 40
CARRY = 21            # ps, slow corner
CLOCK_TO_Q, UNCERTAINTY = 113, 110
base = statistics.median(t["max_ps"] - CARRY * t["tap"] for t in taps) + CLOCK_TO_Q + UNCERTAINTY + margin
print("# written by fpga/hrpwm/scripts/make_inject_sdc.py: each tap of the injection delay line to the pad")
print("set_output_delay -clock hrpwm_fast_clk -max 0 [get_ports {hrpwm_b}]")
for t in taps:
    print(f"set_max_delay -from [get_pins {{u_hrpwm/u_line/launch[{t['cell']}]~FF|CLK}}] "
          f"-to [get_ports {{hrpwm_b}}] {(base + CARRY * t['tap']) / 1000:.3f}")
