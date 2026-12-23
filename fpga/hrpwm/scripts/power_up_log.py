#!/usr/bin/env python3
"""Logs every start of the board while someone switches its supply off and on: which image runs
and whether the FPGA rejected the application image. Ends 90 s after the last change.

    power_up_log.py [MAX_SECONDS]
"""
import sys
import time

from reload_test import status

end = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 900)
starts, rejected, last, misses, changed = 0, 0, None, 0, time.time()
prev_left = None
print(time.strftime("%T"), "logging", flush=True)
while time.time() < end and time.time() - changed < 90:
    s = status(1.0)
    if s is None:
        misses += 1
        if misses == 3 and last != "off":
            last, changed, prev_left = "off", time.time(), None
            print(time.strftime("%T"), "no answer", flush=True)
        time.sleep(0.2)
        continue
    misses = 0
    i, left = s["image"], s.get("fallback_s", 0)
    # a new start also when the fallback timer runs again without a gap seen
    new = last in (None, "off") or (left and prev_left is not None and left > prev_left)
    state = (s["role"], s["fell_back"], i["confirmed"], i["failed"])
    if new or state != last:
        if new:
            starts += 1
            rejected += s["fell_back"]
        changed = time.time()
        print(time.strftime("%T"), f"start {starts}:" if new else "   then", s["role"],
              "REJECTED" if s["fell_back"] else "", f"image {i['crc32']} seq {i['sequence']} tried {i['tried']} confirmed "
              f"{i['confirmed']} failed {i['failed']}, timer {left}", flush=True)
    last, prev_left = state, left
    time.sleep(0.3)
print(f"{starts} starts seen, {rejected} rejected", flush=True)
