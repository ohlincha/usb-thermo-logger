#!/usr/bin/env python3
"""Hantek DSO-2250 USB oscilloscope: firmware upload and single captures.

  python3 -m dso2250 capture -t 10us -v 5      # loads our open firmware, one capture -> CSV + PNG
  python3 -m dso2250 zero -v 5                 # inputs grounded: store 0 V levels
  python3 -m dso2250 capture --simulate        # offline, no scope needed
  python3 -m dso2250 extract DRIVER.sys        # optional: Hantek's firmware, used with --hantek

Protocol facts (command bytes and order) come from public reverse-engineering
notes of the DSO-2250 (OpenHantek's protocol documentation and the
malikalhack/Oscilloscope project history); this implementation is our own.
Gain codes, relays, sample-rate bits, channel select and offset layout were
checked against Hantek's SDK library; captures tested on hardware 2026-12-20.
"""
import argparse
import datetime
import json
import math
import os
import sys
import time

COLD = (0x04B4, 0x2250)      # FX2 boot loader, before firmware upload
WARM = (0x04B5, 0x2250)      # after firmware upload
EP_OUT, EP_IN = 0x02, 0x86
RECORD = 10240               # samples per channel (record length id 1)
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "usb-thermo-logger")
ZERO_FILE = os.path.join(CONFIG_DIR, "dso2250_zero.json")
COUNTS_PER_DIV = 255 / 8     # 8 vertical divisions over the 8-bit ADC
BASE_RATE = 100e6            # S/s per channel, both channels on (vendor timebase table)
VDIVS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5)

# Vendor control requests
REQ_FW, REQ_VALUE, REQ_SPEED, REQ_BEGIN, REQ_OFFSET, REQ_RELAYS = \
    0xA0, 0xA2, 0xB2, 0xB3, 0xB4, 0xB5


# ---------------------------------------------------------------- firmware

HERE = os.path.dirname(os.path.abspath(__file__))
OPEN_FIRMWARE = os.path.join(HERE, "firmware", "dso2250_fw.hex")
OPEN_MANUFACTURER = "ohlincha/usb-thermo-logger"     # string 1 of our firmware


def firmware_candidates(hantek=False):
    """Firmware files to try, in order. Default: our open firmware (built from
    dso2250/firmware/); hantek=True: the firmware extracted from Hantek's driver."""
    if not hantek:
        return [p for p in (os.environ.get("DSO2250_FIRMWARE"), OPEN_FIRMWARE) if p]
    return [os.path.join(CONFIG_DIR, "dso2250_firmware.hex"),
            os.path.join(HERE, "..", "private", "hantek", "fw", "dso2250_firmware.hex")]


def read_ihex(path):
    """Intel HEX -> [(address, bytes)], checksums verified."""
    blocks = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            raw = bytes.fromhex(line[1:])
            if line[0] != ":" or sum(raw) & 0xFF:
                raise ValueError(f"{path}:{n}: bad record")
            length, addr, rtype = raw[0], int.from_bytes(raw[1:3], "big"), raw[3]
            if rtype == 1:
                break
            if rtype == 0:
                blocks.append((addr, raw[4:4 + length]))
    return blocks


def running_firmware():
    """Which firmware a warm scope (04b5:2250) runs: 'open', 'Hantek' or None if none."""
    from . import libusb
    if not libusb.find(*WARM):
        return None
    with libusb.Device(*WARM) as dev:
        return "open" if dev.string(1).strip() == OPEN_MANUFACTURER else "Hantek"


def upload_firmware(hex_path=None, wait=8.0, hantek=False):
    """Load the firmware into a cold scope (04b4:2250) and wait for 04b5:2250.

    The firmware sits in the FX2's RAM only: unplugging the scope returns it to the
    cold boot loader, so a replug is how to switch between firmwares."""
    from . import libusb
    if libusb.find(*WARM):
        running = running_firmware()
        wanted = None if hex_path else ("Hantek" if hantek else "open")
        note = f"; replug the scope to load the {wanted} firmware" \
            if wanted and running != wanted else ""
        return f"{running} firmware already running{note}"
    if not libusb.find(*COLD):
        raise SystemExit("no DSO-2250 found (looked for 04b4:2250 and 04b5:2250)")
    path = hex_path or next((p for p in firmware_candidates(hantek) if os.path.exists(p)), None)
    if not path:
        raise SystemExit("Hantek firmware not found; run: python3 -m dso2250 extract "
                         "/path/to/Dso2250x861.sys" if hantek else
                         f"open firmware not found: {OPEN_FIRMWARE} (cd dso2250/firmware && make)")
    blocks = read_ihex(path)
    with libusb.Device(*COLD) as dev:
        dev.ctrl_out(REQ_FW, b"\x01", value=0xE600)          # CPUCS: hold 8051 in reset
        for addr, data in blocks:
            dev.ctrl_out(REQ_FW, data, value=addr)
        try:
            dev.ctrl_out(REQ_FW, b"\x00", value=0xE600)      # release: firmware starts
        except OSError:
            pass                                             # device may drop at once
    if not libusb.wait_for(*WARM, wait):
        raise SystemExit("scope did not come back as 04b5:2250 after the upload")
    time.sleep(0.3)
    return f"firmware loaded from {path}"


# ---------------------------------------------------------------- settings

def parse_si(text, unit):
    t = text.strip().lower().replace(unit, "").replace("/div", "").strip()
    mult = {"n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3}
    if t and t[-1] in mult:
        return float(t[:-1]) * mult[t[-1]]
    return float(t)


def gain_settings(vdiv):
    """V/div -> (gain code, relay A on, relay B on, range index 0..8).

    From the vendor DLL (dsoSetVoltageAndCouplingFirst/Second): range index
    0..8 = 10 mV .. 5 V/div; gain code = (0, 2, 3)[index % 3]; relay byte 1
    is active (0xFB) below 1 V/div, relay byte 2 (0xF7) below 100 mV/div.
    The calibration table has one slot per range index.
    """
    v = min(VDIVS, key=lambda x: abs(math.log(x / vdiv)))
    if abs(math.log(v / vdiv)) > 0.01:
        raise SystemExit(f"{vdiv} V/div not available; use one of {VDIVS}")
    i = VDIVS.index(v)
    return (0, 2, 3)[i % 3], i < 6, i < 3, i


def downsampler_for(sample_rate):
    n = max(1, min(65536, math.ceil(BASE_RATE / sample_rate - 1e-9)))
    return n, BASE_RATE / n


# ---------------------------------------------------------------- the scope

class DSO2250:
    def __init__(self, hantek=False):
        from . import libusb
        upload_firmware(hantek=hantek)
        self.dev = libusb.Device(*WARM, interface=0, alt=0)

    def close(self):
        self.dev.close()

    def cmd(self, data):
        """Bulk command: announce (0xB3), check link speed (0xB2), send."""
        self.dev.ctrl_out(REQ_BEGIN, bytes([0x0F, 3, 3, 3, 0, 0, 0, 0, 0, 0]))
        self.dev.ctrl_in(REQ_SPEED, 10)
        self.dev.bulk_out(EP_OUT, bytes(data))

    def read(self, n=512, timeout=500):
        return self.dev.bulk_in(EP_IN, n, timeout)

    def configure(self, s):
        """s: dict with vdiv1, vdiv2, dc1, dc2, source, slope, level, pretrigger, downsampler."""
        g1, g2 = gain_settings(s["vdiv1"]), gain_settings(s["vdiv2"])
        src = {"ch1": 2, "ch2": 3, "ext": 0}[s["source"]]
        slope = 0 if s["slope"] == "rising" else 1
        n = s["downsampler"]
        # From the vendor DLL's timebase table: byte 2 = 0x03 for 100 MS/s,
        # 0x02 plus divider word 0x10001 - n for 100 MS/s / n (n >= 2).
        rate_bits = 0x02 if n > 1 else 0x03
        rate_val = (0x10001 - n) & 0xFFFF if n > 1 else 0
        # Checked on hardware: this value is the number of samples AFTER the trigger.
        pos = int(round((1 - s["pretrigger"]) * RECORD))
        pre, post = 0x7FFFE - RECORD + pos, 0x7FFFE - pos
        arming = [
            [0x0C, 0x0F, src | slope << 2, 0, 2, 0, 0, 0],   # trigger source/slope
            [0x0B, 0x0F, 2, 0],                              # channels: 2 = CH1 + CH2 (0 = CH1 only)
            [0x0D, 0x0F, 1, 0],                              # record length 10240
            [0x0E, 0x00, rate_bits, 0, rate_val & 0xFF, rate_val >> 8, 0, 0],
            [0x0F, 0x00, *pre.to_bytes(3, "little"), 0, *post.to_bytes(3, "little"), 0, 0, 0],
        ]

        def arm():
            self.cmd([0x09, 0x00])                           # logic data: drain one packet
            self.read()
            for c in arming:
                self.cmd(c)

        self.cmd([0x00, 0x0F, 0, 0, 0, 0, 0, 0])             # filter
        arm()
        self.cmd([0x07, 0x0F, g1[0] | g2[0] << 2 | 0x30, 0, 0, 0, 0, 0])
        relays = bytearray(17)
        relays[1] = 0xFB if g1[1] else 0x04
        relays[2] = 0xF7 if g1[2] else 0x08
        relays[3] = 0xFD if s["dc1"] else 0x02
        relays[4] = 0xDF if g2[1] else 0x20
        relays[5] = 0xBF if g2[2] else 0x40
        relays[6] = 0xEF if s["dc2"] else 0x10
        relays[7] = 0xFE if s["source"] == "ext" else 0x01
        self.dev.ctrl_out(REQ_RELAYS, relays)
        cal = self.dev.ctrl_in(REQ_VALUE, 72, value=0x08)
        self.calibration = cal.hex()
        centres = []
        for ch, g in ((0, g1), (1, g2)):
            b = (ch * 9 + g[3]) * 4
            lo, hi = int.from_bytes(cal[b:b + 2], "big"), int.from_bytes(cal[b + 2:b + 4], "big")
            centres.append((lo + hi) // 2)
        tv = s["vdiv1"] if s["source"] != "ch2" else s["vdiv2"]
        trig = max(0, min(0xFD, int((0.5 + s["level"] / (8 * tv)) * 0xFD + 0.5)))
        offset = bytearray(17)
        offset[0:2] = bytes([0x20 | (centres[0] >> 8 & 0x0F), centres[0] & 0xFF])
        offset[2:4] = bytes([0x30 | (centres[1] >> 8 & 0x0F), centres[1] & 0xFF])
        offset[4:6] = bytes([0x20, trig])
        self.dev.ctrl_out(REQ_OFFSET, offset)
        arm()
        self.offset_dac = centres

    def state(self):
        self.cmd([0x04, 0x00])
        self.cmd([0x06, 0x00])
        self.dev.ctrl_in(REQ_SPEED, 10)
        r = self.read(512)
        return r[0], (r[1] << 16) | (r[3] << 8) | r[2]

    def acquire(self, timeout, auto=True):
        """Arm, wait for a trigger (force one after timeout if auto). -> (raw, tp, forced)."""
        self.cmd([0x03, 0x00])                               # start sampling
        self.cmd([0x04, 0x00])                               # enable trigger
        end, forced = time.monotonic() + timeout, False
        while True:
            st, tp = self.state()
            if st == 3:
                break
            if time.monotonic() > end:
                if not auto or forced:
                    raise SystemExit(f"no trigger within {timeout} s (state {st})")
                self.cmd([0x02, 0x00])                       # force trigger
                forced, end = True, time.monotonic() + 2.0
            time.sleep(0.02)
        self.cmd([0x05, 0x00])
        self.dev.ctrl_in(REQ_SPEED, 10)
        raw = bytearray()
        while len(raw) < 2 * RECORD:
            raw += self.read(512, 1000)
        return bytes(raw[:2 * RECORD]), tp, forced


def trigger_index(value):
    """Capture-state trigger point -> sample index (each set bit flips all lower bits)."""
    bit = 1
    while bit <= value:
        if value & bit:
            value ^= bit - 1
        bit <<= 1
    return value


def split_channels(raw, tp, rotate=True):
    """Interleaved CH2,CH1 byte pairs in a ring buffer -> (ch1, ch2) raw counts."""
    start = (2 * trigger_index(tp)) % len(raw) if rotate else 0
    r = raw[start:] + raw[:start]
    return list(r[1::2]), list(r[0::2])


# ---------------------------------------------------------------- simulation

def simulate(s, rate):
    """A plausible RS-232 byte on CH1 (±7 V, with ringing) and its TTL copy on CH2."""
    import random
    baud, bits = 9600, [0] + [1, 0] * 4 + [1]                # start, 0x55, stop
    raw = bytearray(2 * RECORD)
    z = 128
    for i in range(RECORD):
        t = i / rate - s["pretrigger"] * RECORD / rate
        k = int(t * baud) if t >= 0 else -1
        level = bits[k] if 0 <= k < len(bits) else 1
        prev = bits[k - 1] if 1 <= k < len(bits) else 1
        v1 = -7.0 if level else 7.0                          # RS-232: mark = negative
        if t >= 0 and level != prev:
            dt = t - k / baud
            v1 += (14 if level else -14) * math.exp(-dt / 2e-6) * math.cos(2 * math.pi * 1.5e6 * dt)
        v2 = 3.3 if level else 0.0
        c1 = z + v1 / s["vdiv1"] * COUNTS_PER_DIV + random.gauss(0, 0.6)
        c2 = z + v2 / s["vdiv2"] * COUNTS_PER_DIV + random.gauss(0, 0.6)
        raw[2 * i] = max(0, min(255, round(c2)))
        raw[2 * i + 1] = max(0, min(255, round(c1)))
    return bytes(raw)


# ---------------------------------------------------------------- output

def load_zero():
    try:
        with open(ZERO_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def zero_key(vdiv, dc):
    return f"{vdiv:g}V/{'DC' if dc else 'AC'}"


def save_csv(path, t, ch1, ch2, raw1, raw2, meta):
    with open(path, "w") as f:
        for k, v in meta.items():
            f.write(f"# {k}: {v}\n")
        f.write("time_s,ch1_V,ch2_V,ch1_raw,ch2_raw\n")
        for row in zip(t, ch1, ch2, raw1, raw2):
            f.write(f"{row[0]:.9e},{row[1]:.4f},{row[2]:.4f},{row[3]},{row[4]}\n")


def save_png(path, t, ch1, ch2, title, s):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed: PNG skipped (sudo apt install python3-matplotlib)")
        return False
    span = t[-1] - t[0]
    scale, unit = next((m, u) for m, u in ((1e-6, "µs"), (1e-3, "ms"), (1, "s"))
                       if span < 2000 * m)
    x = [v / scale for v in t]
    fig, ax = plt.subplots(figsize=(10, 5), dpi=120)
    colors = {"CH1": "#257de0", "CH2": "#f47230"}
    for name, y, vd in (("CH1", ch1, s["vdiv1"]), ("CH2", ch2, s["vdiv2"])):
        ax.plot(x, y, color=colors[name], lw=1.0, label=f"{name} ({vd:g} V/div)")
        ax.annotate(name, (x[-1], y[-1]), xytext=(4, 0), textcoords="offset points",
                    color="#191919", va="center", fontsize=9)
    ax.set_xlabel(f"Time ({unit})")
    ax.set_ylabel("Voltage (V)")
    ax.set_title(title, fontsize=10, color="#191919", loc="left")
    ax.grid(True, color="#e6e6e6", lw=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#999999")
    ax.tick_params(colors="#666666")
    ax.legend(loc="upper right", frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return True


# ---------------------------------------------------------------- CLI

PROBE_FILE = os.path.join(CONFIG_DIR, "dso2250_probes.json")


def settle_probes(a):
    """Probe factors given on the command line are remembered; otherwise the remembered ones (x10) apply."""
    try:
        with open(PROBE_FILE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    given = {k: v for k, v in (("ch1", a.probe), ("ch2", a.probe2)) if v}
    if given:
        saved.update(given)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(PROBE_FILE, "w") as f:
            json.dump(saved, f)
    a.probe = a.probe or saved.get("ch1", 10.0)
    a.probe2 = a.probe2 or saved.get("ch2", a.probe)


def probe2(a):
    return a.probe2 if getattr(a, "probe2", None) else a.probe


def settings_from(a):
    tdiv = parse_si(a.timebase, "s")
    rate = a.rate and parse_si(a.rate, "s/s") or RECORD / (10 * tdiv)
    n, actual = downsampler_for(rate)
    v2 = a.vdiv2 if a.vdiv2 is not None else a.vdiv
    p2 = probe2(a)
    return {"vdiv1": a.vdiv, "vdiv2": v2, "dc1": a.coupling == "dc", "dc2": a.coupling == "dc",
            "source": a.trigger, "slope": a.slope, "level": a.level / (p2 if a.trigger == "ch2" else a.probe),
            "pretrigger": a.pretrigger, "downsampler": n, "rate": actual}


def run_capture(a, zero_only=False):
    s = settings_from(a)
    rate = s["rate"]
    forced, tp, extra = False, 0, {}
    if a.simulate:
        raw = simulate(s, rate)
    else:
        scope = DSO2250(hantek=a.hantek)
        try:
            scope.configure(s)
            raw, tp, forced = scope.acquire(a.timeout, auto=not a.normal or zero_only)
            extra = {"offset DAC": scope.offset_dac, "calibration table": scope.calibration}
        finally:
            scope.close()
    raw1, raw2 = split_channels(raw, tp, rotate=not a.no_rotate)
    if zero_only:
        zeros = load_zero()
        z1, z2 = sum(raw1) / len(raw1), sum(raw2) / len(raw2)
        zeros.setdefault("ch1", {})[zero_key(s["vdiv1"], s["dc1"])] = round(z1, 2)
        zeros.setdefault("ch2", {})[zero_key(s["vdiv2"], s["dc2"])] = round(z2, 2)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(ZERO_FILE, "w") as f:
            json.dump(zeros, f, indent=1)
        print(f"0 V levels: CH1 {z1:.2f}, CH2 {z2:.2f} counts -> {ZERO_FILE}")
        return
    zeros = load_zero()
    z1 = zeros.get("ch1", {}).get(zero_key(s["vdiv1"], s["dc1"]))
    z2 = zeros.get("ch2", {}).get(zero_key(s["vdiv2"], s["dc2"]))
    zero_note = "stored (zero command)" if z1 is not None and z2 is not None \
        else "assumed mid-scale 128 (run the zero command for accurate levels)"
    z1 = 128.0 if z1 is None else z1
    z2 = 128.0 if z2 is None else z2
    k1 = s["vdiv1"] * a.probe / COUNTS_PER_DIV
    k2 = s["vdiv2"] * probe2(a) / COUNTS_PER_DIV
    ch1 = [(c - z1) * k1 for c in raw1]
    ch2 = [(c - z2) * k2 for c in raw2]
    t0 = -s["pretrigger"] * RECORD / rate
    t = [t0 + i / rate for i in range(RECORD)]
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = a.out or f"dso2250-{stamp}"
    meta = {
        "instrument": "Hantek DSO-2250" + (" (simulated)" if a.simulate else ""),
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "sample rate S/s": f"{rate:g} (downsampler {s['downsampler']}; base rate assumed {BASE_RATE:g})",
        "V/div": f"CH1 {s['vdiv1']:g} (x{a.probe:g} probe), CH2 {s['vdiv2']:g} (x{probe2(a):g} probe)",
        "coupling": a.coupling.upper(),
        "trigger": f"{s['source'].upper()} {s['slope']} {a.level:g} V, pretrigger {s['pretrigger']:g}"
                   + (" - FORCED (no trigger seen)" if forced else ""),
        "trigger point raw": tp,
        "time 0": "trigger, assuming the record starts pretrigger x record length before it",
        "0 V level": f"CH1 {z1:.2f}, CH2 {z2:.2f} counts, {zero_note}",
        **extra,
    }
    save_csv(base + ".csv", t, ch1, ch2, raw1, raw2, meta)
    title = (f"DSO-2250{' (simulated)' if a.simulate else ''}  {stamp}  "
             f"{rate / 1e6:g} MS/s  trigger {s['source'].upper()} {s['slope']}"
             + ("  FORCED" if forced else ""))
    png = save_png(base + ".png", t, ch1, ch2, title, s)
    for name, y in (("CH1", ch1), ("CH2", ch2)):
        print(f"{name}: min {min(y):.3f} V, max {max(y):.3f} V")
    print(f"saved {base}.csv" + (f" and {base}.png" if png else ""))
    if forced:
        print("no trigger edge seen: capture was forced")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m dso2250", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    e = sub.add_parser("extract", help="extract firmware from your copy of the Hantek driver")
    e.add_argument("driver")
    e.add_argument("--out")
    f = sub.add_parser("firmware", help="upload the firmware (capture does this itself)")
    f.add_argument("--hex", help="Intel HEX file to load instead")
    f.add_argument("--hantek", action="store_true",
                   help="load Hantek's firmware (from extract) instead of the open one")
    for name, helptext in (("capture", "one capture of both channels -> CSV + PNG"),
                           ("zero", "inputs grounded: store each channel's 0 V level")):
        c = sub.add_parser(name, help=helptext)
        c.add_argument("-t", "--timebase", default="10us", help="time/div, record = 10 div (10us)")
        c.add_argument("--rate", help="sample rate instead of --timebase, e.g. 10M")
        c.add_argument("-v", "--vdiv", type=float, default=5.0, help="V/div at the input (5)")
        c.add_argument("--vdiv2", type=float, help="CH2 V/div if different")
        c.add_argument("--probe", type=float, help="CH1 probe factor, remembered (default x10)")
        c.add_argument("--probe2", type=float, help="CH2 probe factor, remembered (default: as CH1)")
        c.add_argument("--coupling", choices=("dc", "ac"), default="dc")
        c.add_argument("--trigger", choices=("ch1", "ch2", "ext"), default="ch1")
        c.add_argument("--slope", choices=("rising", "falling"), default="rising",
                       help="rising suits the RS-232 start bit (rising)")
        c.add_argument("--level", type=float, default=0.0, help="trigger level, V (0)")
        c.add_argument("--pretrigger", type=float, default=0.1, help="fraction before trigger")
        c.add_argument("--timeout", type=float, default=3.0, help="s to wait for a trigger")
        c.add_argument("--normal", action="store_true", help="fail instead of forcing a trigger")
        c.add_argument("--no-rotate", action="store_true", help="don't align to trigger point")
        c.add_argument("--simulate", action="store_true", help="offline: simulated signal")
        c.add_argument("-o", "--out", help="output name without extension")
        c.add_argument("--hantek", action="store_true",
                       help="if the scope needs firmware, load Hantek's instead of the open one")
    a = ap.parse_args(argv)
    try:
        if a.command == "extract":
            from . import extract_firmware
            extract_firmware.main([a.driver] + (["--out", a.out] if a.out else []))
        elif a.command == "firmware":
            print(upload_firmware(a.hex, hantek=a.hantek))
        else:
            settle_probes(a)
            run_capture(a, zero_only=a.command == "zero")
    except OSError as err:
        sys.exit(f"USB: {err}")


if __name__ == "__main__":
    main()
