#!/bin/bash
# Calibrates the phase shift modulator's four delay lines on the board and measures the phase with
# and without the tables, about 35 minutes:
#   calibrate_phase_shift.sh RESULTS_PREFIX        e.g. fpga/hrpwm/results/2026-12-23_ps
# Every step has a time limit: a scope whose USB link into WSL has frozen hangs for ever.
set -eo pipefail
R=${1:?results prefix}; S=$(dirname "$(readlink -f "$0")")
PY="timeout -s KILL 1000 $HOME/waveforms_setup_for_claude/venv/bin/python -I $S/measure_phase_shift.py"
step() { echo "$(date +%T) $*"; }
for p in 1 2; do step "taps $p"; $PY taps --out ${R}_taps$p; done
$PY tables --out ${R}_tables.json ${R}_taps1 ${R}_taps2
# without first: the image starts with even tables, and loading is for good
for p in 1 2; do step "phase, even tables $p"; $PY phase --out ${R}_phase_even$p; done
for p in 1 2; do step "phase, calibrated $p"; $PY phase --tables ${R}_tables.json --out ${R}_phase_cal$p; done
step finished
