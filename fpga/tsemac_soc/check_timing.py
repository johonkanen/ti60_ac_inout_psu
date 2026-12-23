#!/usr/bin/env python3
"""Whether a finished build can be used, which efx_run does not say (build.sh runs this):
- the delays the Interface Designer gives for the registers in the HyperRAM's, the RGMII's and the
  SPI flash's pins are all in the project's constraints. They are copied into tsemac_soc.sdc and
  change with the pins, their registers' settings and Efinity's version.
- no clock relationship has a negative slack, setup or hold.

    check_timing.py OUTFLOW_DIR PROJECT SDC
"""
import re
import sys

PINS = re.compile(r"rgmii|hbc_|system_spi")


def missing_constraints(suggested, used):
    used = {" ".join(line.split()) for line in used}
    lines = (" ".join(line.split()) for line in suggested)
    return [l for l in lines if re.match(r"set_(in|out)put_delay ", l) and PINS.search(l) and l not in used]


def slacks(report):
    """[(setup or hold, launch clock, capture clock, slack ns)] of the clock relationship summary."""
    rows, kind = [], None
    for line in report:
        if "Clock Relationship Summary (end)" in line:
            break
        if m := re.match(r"(Setup|Hold) \((Max|Min)\) Clock Relationship", line):
            kind = m[1].lower()
        elif kind and (m := re.match(r"\s*(\S+)\s+(\S+)\s+-?[\d.]+\s+(-?[\d.]+)\s+\(", line)):
            rows.append((kind, m[1], m[2], float(m[3])))
    return rows


def main():
    out, project, sdc = sys.argv[1:]
    missing = missing_constraints(open(f"{out}/{project}.pt.sdc"), open(sdc))
    for l in missing:
        print(f"not in {sdc}: {l}", file=sys.stderr)
    rows = slacks(open(f"{out}/{project}.timing.rpt"))
    if {r[0] for r in rows} != {"setup", "hold"}:
        sys.exit(f"no slacks found in {out}/{project}.timing.rpt")
    failed = [r for r in rows if r[3] < 0]
    for kind, a, b, slack in failed:
        print(f"timing not met: {kind} {a} -> {b}, slack {slack} ns", file=sys.stderr)
    if missing or failed:
        sys.exit(1)
    print("timing met, least slack:", ", ".join(
        "{0} {3} ns ({1} -> {2})".format(*min((r for r in rows if r[0] == k), key=lambda r: r[3])) for k in ("setup", "hold")))


if __name__ == "__main__":
    main()
