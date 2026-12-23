#!/bin/bash
# Calibrates the carry delay line on the board and measures b's PWM with it, about 20 minutes:
# two tap sweeps, the table from them (tap_table.py), then the PWM's widths by the table and by the
# taps per clock in turn, and the comparison (plot_table.py).
#   calibrate_line.sh RESULTS_PREFIX [TAPS_PER_CLOCK]      e.g. fpga/hrpwm/results/2026-12-23
# Every step is stopped after 8 minutes: a scope whose USB link into WSL has frozen hangs for ever.
set -eo pipefail
R=${1:?results prefix}; F=${2:-57.6}; S=$(dirname "$(readlink -f "$0")")
PY="timeout -s KILL 480 $HOME/waveforms_setup_for_claude/venv/bin/python -I"
step() { echo "$(date +%T) $*"; }
for p in 1 2; do step "tap pass $p"; $PY $S/measure.py sweep --what tap --captures 4 --out ${R}_tap_pass$p | tail -1; done
$PY $S/tap_table.py ${R}_tap_table.json ${R}_tap_pass1 ${R}_tap_pass2
for p in 1 2; do
    step "table run $p"; $PY $S/measure.py sweep --what pwm --codes=-32:33 --captures 4 --table ${R}_tap_table.json --out ${R}_pwm_table_run$p
    step "factor run $p"; $PY $S/measure.py sweep --what pwm --codes=-32:33 --captures 4 --per-clock $F --out ${R}_pwm_factor_run$p
done
$PY $S/plot_table.py ${R}_pwm_table_run1/table_vs_factor.png --factor ${R}_pwm_factor_run1 ${R}_pwm_factor_run2 \
    --table ${R}_pwm_table_run1 ${R}_pwm_table_run2
step finished
