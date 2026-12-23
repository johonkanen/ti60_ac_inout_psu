#!/bin/bash
# check_fine_edge_lines.py for the last application image, each line in a process of its own:
#   check_fine_edge_lines.sh OUT.json [REFERENCE.json]
S=$(dirname "$(readlink -f "$0")"); OUT=$(readlink -f "$1"); REF=${2:+$(readlink -f "$2")}
cd "$S/../../tsemac_soc" || exit 1
unset NO_PROXY; source "${EFINITY_SETUP:-$HOME/efinity/2026.2/bin/setup.sh}" > /dev/null
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pids=()
for i in 0 1 2 3; do
    LINE=$i efx_py "$S/check_fine_edge_lines.py" tsemac_soc_application.xml outflow_application \
        work_pnr_application "$T/$i.json" $REF > "$T/$i.log" 2>&1 & pids+=($!)
done
status=0
for i in 0 1 2 3; do
    wait "${pids[$i]}" || status=1
    grep -E "^(hrpwm|Traceback|[A-Za-z]*Error)" "$T/$i.log" || { echo "line $i: no result"; status=1; }
done
python3 -I -c "
import json, sys
r = {}
for i in range(4): r.update(json.load(open(f'$T/{i}.json')))
json.dump(r, open('$OUT', 'w'), indent=1)" || status=1
exit $status
