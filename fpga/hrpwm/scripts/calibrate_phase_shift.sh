#!/bin/bash
# Calibrates the phase shift modulator's four delay lines after a new build, about 4 minutes:
#   calibrate_phase_shift.sh RESULTS_PREFIX        e.g. fpga/hrpwm/results/2026-12-23_cal
# The taps are measured inside the FPGA with three patterns, one table an edge is made for all six
# fast clocks and loaded; then the scope finds the trims. A table for each fast clock (tables --phase)
# gained 1 ps of 13 and holds only for what the outputs were doing: not done here.
# Every step has a time limit: a scope whose USB link into WSL has frozen hangs for ever.
set -eo pipefail
R=${1:?results prefix}; S=$(dirname "$(readlink -f "$0")")
PY="timeout -s KILL 300 $HOME/waveforms_setup_for_claude/venv/bin/python -I $S"
step() { echo "$(date +%T) $*"; }
for p in 10 12 13; do step "taps, period $p"; $PY/measure_inside.py taps --period $p --out ${R}_inside_p$p; done
$PY/measure_inside.py tables ${R}_inside_p10 ${R}_inside_p12 ${R}_inside_p13 --out ${R}_tables.json
step "load"; $PY/measure_phase_shift.py load ${R}_tables.json
step "trims"; $PY/measure_phase_shift.py trims --out ${R}_trims.json
# the trims are those the modulator ran with last: into the flash, for every start of this image
step "store"; $PY/measure_phase_shift.py store ${R}_tables.json ${R}_trims.json
step finished
