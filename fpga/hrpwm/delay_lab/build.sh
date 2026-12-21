#!/bin/bash
# The delay line lab (see delay_lab_top.vhd): interface, compile, then the taps' delays.
#   ./build.sh            -> outflow/, then taps.py's report
# HRPWM_LAB_GENERICS overrides the top's generics, e.g. "g_other_bits=12".
set -e
cd "$(dirname "$0")"
EFINITY_SETUP=${EFINITY_SETUP:-$HOME/efinity/2026.2/bin/setup.sh}
unset NO_PROXY
source "$EFINITY_SETUP"
python3 gen_peri.py
efx_run --prj delay_lab.xml --flow compile
efx_py taps.py delay_lab.xml
