#!/usr/bin/env python3
"""Reloads the FPGA from its flash again and again and counts how often the image is rejected
(docs/hrpwm_plan.md, "Images that do not load"). 

    reload_test.py [N]                          reloads only, nothing is written to the flash
    reload_test.py --upload N FILE [FILE ...]   N rounds of uploading each application_update.bin
                                                in turn, the FPGA reloading after each

The reload command goes to remote_update.vhd's register through the telnet shell's devmem. Stops at
the first rejection: the board then stays in the golden image until a power cycle. Only with the
control board out of the baseboard: all outputs go away at each reload.
"""
import json
import re
import socket
import sys
import time
import urllib.request
import zlib

BOARD = "192.168.20.11"
RECONFIGURE = "devmem 0xf8130c88 32 0x52434601"      # register 802: "RCF", image 1


def status(timeout=0.7):
    try:
        with urllib.request.urlopen(f"http://{BOARD}/update", timeout=timeout) as r:
            return json.load(r)["fpga"]
    except (OSError, ValueError, KeyError):
        return None


def shell(command, wait=1.0):
    """Sends one command to the telnet shell, returns what came back."""
    out = b""
    with socket.create_connection((BOARD, 23), timeout=5) as s:
        s.settimeout(0.3)
        for data in (None, command.encode() + b"\r\n"):
            if data:
                s.sendall(data)
            end = time.time() + wait
            while time.time() < end:
                try:
                    got = s.recv(4096)
                    if not got:
                        break
                    out += got
                except socket.timeout:
                    pass
                except OSError:
                    break
    return re.sub(rb"\xff[\xfb-\xfe].|\x1b\[[0-9;]*[A-Za-z]", b"", out).decode(errors="replace")


def upload_test(rounds, files):
    s = status(3)
    if not s or s["role"] != "application" or s["fell_back"]:
        sys.exit(f"not in an application image: {s}")
    count = 0
    for _ in range(rounds):
        for path in files:
            data = open(path, "rb").read()
            crc = f"{zlib.crc32(data[64:]):08x}"
            before = s["image"]["crc32"]
            req = urllib.request.Request(f"http://{BOARD}/update", data=data, method="POST",
                                         headers={"Content-Type": "application/octet-stream"})
            t = time.time()
            with urllib.request.urlopen(req, timeout=60) as r:
                reply = json.load(r)
            if not reply["ok"] or reply["message"] != "reconfiguring":
                sys.exit(f"{crc}: not taken: {reply}")
            up, t = time.time() - t, time.time()
            s = None
            while time.time() - t < 100:
                time.sleep(0.2)
                s = status()
                if s and (s["role"] == "golden" or (s["image"]["crc32"] == crc and s["image"]["confirmed"])):
                    break
            count += 1
            if not s or not s["fell_back"] and s["role"] != "application":
                sys.exit(f"{count}: {crc} from {before}: loaded but NEVER CAME UP on the network, {time.time() - t:.1f} s: {s}; "
                         "its timer brings the golden image back 120 s after the load")
            if not s or s["role"] != "application":
                sys.exit(f"{count}: {crc} from {before}: REJECTED, {time.time() - t:.1f} s after the upload: {s}")
            print(f"{count}: {crc} from {before}: loaded and confirmed ({up:.1f} s upload, {time.time() - t:.1f} s)", flush=True)
    print(f"{count} of {count} uploads loaded")


def main():
    if sys.argv[1:2] == ["--upload"]:
        return upload_test(int(sys.argv[2]), sys.argv[3:])
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    s = status(3)
    if not s or s["role"] != "application" or not s["image"]["confirmed"]:
        sys.exit(f"not in a confirmed application image: {s}")
    crc = s["image"]["crc32"]
    print(f"image {crc}, {s['image']['size']} bytes, sequence {s['image']['sequence']}", flush=True)
    loads = []
    for i in range(1, n + 1):
        echo = shell(RECONFIGURE, 0.5)
        t = time.time()
        gone = False
        while time.time() - t < 100:
            s = status()
            gone |= s is None
            # a new start has its fallback timer running again
            if s and (gone or s.get("fallback_s", 0) > 0 or s["role"] == "golden"):
                break
            if s and time.time() - t > 8:
                sys.exit(f"{i}: the board did not reload; the shell said: {echo!r}")
            time.sleep(0.1)
        else:
            sys.exit(f"{i}: no answer for 100 s")
        took = time.time() - t
        if s["role"] != "application":
            sys.exit(f"{i}: REJECTED after {took:.1f} s: {s}")
        # the design's own timer counts down from 120 s: how long it runs already
        runs = 120 - s["fallback_s"] if s.get("fallback_s") else float("nan")
        loads.append(took - runs)
        print(f"{i}: loaded, answers after {took:.1f} s: loading {took - runs:.1f}, running {runs:.0f}", flush=True)
    # leave it with its fallback timer stopped
    t = time.time()
    while time.time() - t < 40:
        s = status(2)
        if s and s.get("fallback_s") == 0:
            print(f"{n} of {n} loads good; loading took (s, +-1): " + " ".join(f"{x:.0f}" for x in sorted(loads)))
            return
        time.sleep(1)
    sys.exit(f"the fallback timer was not stopped: {s}")


if __name__ == "__main__":
    main()
