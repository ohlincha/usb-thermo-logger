#!/usr/bin/env python3
"""Extract the Hantek DSO-2250 FX2 firmware from the user's own copy of the
Windows loader driver (Dso2250x861.sys, DSO2250AMD641.sys, ...).

The firmware is not ours to distribute: this script only reads the driver the
user already has and writes Intel HEX files next to it (or to --out).

The loader driver stores two tables of fixed-size 22-byte records
(uint16 length, uint16 address, uint8 type, 16 data bytes, 1 pad byte), each
ending with an Intel HEX end-of-file record: the scope firmware (the larger
table) and a small second-stage loader (not needed: the firmware fits in the
FX2's internal RAM). We find them by scanning for runs of
well-formed records, so no PE symbol table is needed.
"""
import argparse
import os
import struct
import sys

REC = 22
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".config", "usb-thermo-logger")


def _record(buf, off):
    if off + REC > len(buf):
        return None
    length, addr, rtype = struct.unpack_from("<HHB", buf, off)
    if rtype == 0 and 1 <= length <= 16:
        return length, addr, rtype, bytes(buf[off + 5:off + 5 + length])
    if rtype == 1 and length == 0:
        return 0, addr, 1, b""
    return None


def find_tables(buf, min_records=8):
    """Return [(offset, [records])] for each run of records that ends in EOF."""
    tables = []
    for phase in range(REC):
        off = phase
        run, start = [], None
        while off + REC <= len(buf):
            rec = _record(buf, off)
            if rec is None:
                run, start = [], None
            else:
                if start is None:
                    start = off
                run.append(rec)
                if rec[2] == 1:
                    if len(run) >= min_records:
                        tables.append((start, run))
                    run, start = [], None
            off += REC
    tables.sort()
    return tables


def to_ihex(records):
    lines = []
    for length, addr, rtype, data in records:
        body = struct.pack(">BHB", length, addr, rtype) + data
        csum = (-sum(body)) & 0xFF
        lines.append(":" + (body + bytes([csum])).hex().upper())
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("driver", help="Dso2250x861.sys or DSO2250AMD641.sys")
    ap.add_argument("--out", help=f"output folder (default: {DEFAULT_DIR})")
    a = ap.parse_args(argv)
    buf = open(a.driver, "rb").read()
    tables = find_tables(buf)
    if len(tables) < 2:
        sys.exit(f"{a.driver}: found {len(tables)} record table(s), need 2 "
                 "(firmware + loader); try the *1.sys loader driver")
    out = a.out or DEFAULT_DIR
    os.makedirs(out, exist_ok=True)
    names = ["dso2250_firmware.hex", "dso2250_loader.hex"]
    # Table order differs between the x86 and x64 drivers: the firmware is the
    # larger one.
    pair = sorted(tables[:2], key=lambda t: -sum(r[0] for r in t[1]))
    for name, (off, recs) in zip(names, pair):
        nbytes = sum(r[0] for r in recs)
        path = os.path.join(out, name)
        with open(path, "w") as f:
            f.write(to_ihex(recs))
        print(f"{path}: {len(recs)} records, {nbytes} bytes (file offset 0x{off:x})")


if __name__ == "__main__":
    main()
