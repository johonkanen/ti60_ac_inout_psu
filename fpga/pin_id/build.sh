#!/bin/bash
# Pin identification design (see gen_peri.py): every safe GPIO toggles at its own rate.
#   ./build.sh                    -> generate peri.xml, top and pin_map.csv, compile
#   ./build.sh program [ftdi_url] -> load the last build over JTAG (not the flash)
#   ./build.sh update             -> outflow/pin_id_update.bin for the board's network update
#                                    (see make_update.py: how the board comes back)
set -e
cd "$(dirname "$0")"

EFINITY_SETUP=${EFINITY_SETUP:-$HOME/efinity/2026.2/bin/setup.sh}
unset NO_PROXY   # Efinity's configparser chokes on both no_proxy and NO_PROXY being set
source "$EFINITY_SETUP"

if [ "$1" = "program" ]; then
    # Always an explicit URL: efx_run --flow program picks the first cable it finds.
    export EFINITY_USER_DIR=${EFINITY_USER_DIR:-$HOME/.efinity}
    JTAG_URL=${2:-ftdi://0x0403:0x6011:FT80TJL7/2}
    "$EFINITY_HOME/bin/python3" "$EFXPGM_HOME/bin/efx_pgm/ftdi_program.py" outflow/pin_id.bit -m jtag -u "$JTAG_URL"
    exit
fi

if [ "$1" = "update" ]; then
    python3 make_update.py
    exit
fi

python3 gen_peri.py
efx_run --prj pin_id.xml
python3 make_update.py
