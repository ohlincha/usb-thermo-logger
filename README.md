# USB Thermo Logger

Live display, plot and CSV logging for **PCsensor TEMPer-compatible** USB thermometers and hygrometers, on
Windows, macOS and Linux. Pure Python standard library (Tk GUI); no drivers or packages to install.

**Latest release: [0.2.3](https://github.com/ohlincha/usb-thermo-logger/releases/latest)** (25 November 2026): installers for Windows, macOS and Linux.

*TEMPer is a trademark of PCsensor. This project is independent and not affiliated with or endorsed by
PCsensor; the name is used only to describe compatible hardware.*

![USB Thermo Logger with two sensors (simulated readings)](docs/screenshot.png)

**User manual:** [docs/MANUAL.md](docs/MANUAL.md), printable as
[docs/UsbThermoLogger-Manual.pdf](docs/UsbThermoLogger-Manual.pdf), and in the program under *Help ▸ Manual*.

| USB ID | Device | Firmware (USB product string) | Reads |
|---|---|---|---|
| 0c45:7401 | TEMPer | TEMPerV1.4 | temperature |
| 0c45:7402 | TEMPerHUM | TEMPERHUM1V1.0 | temperature, relative humidity |
| 0c45:7403 | TH1000iso thermocouple interface | TH1000isoV1.5 | internal (cold-junction) temperature; probe inputs reported raw |

Several sensors can be read at once. Linux lists 0c45:7403 as "Foot Switch": that ID is shared with PCsensor
foot pedals.

## Install

On Debian 13 and Ubuntu 24.04 the simplest way is the APT repository, which also brings updates with
`sudo apt upgrade`:

```
sudo apt install -y curl
sudo install -d -m 0755 /etc/apt/keyrings
sudo curl -fsSL https://ohlincha.github.io/apt/ohlincha.gpg -o /etc/apt/keyrings/ohlincha.gpg
echo "deb [signed-by=/etc/apt/keyrings/ohlincha.gpg] https://ohlincha.github.io/apt trixie main" \
  | sudo tee /etc/apt/sources.list.d/ohlincha.list
sudo apt update && sudo apt install usb-thermo-logger
```

On Ubuntu 24.04 write `noble` instead of `trixie`.

Installers are attached to each [release](https://github.com/ohlincha/usb-thermo-logger/releases):

- **Windows:** `ThermoLogger.exe` (GUI) and `thermo-logger-cli.exe` (command line). Uses Windows' own HID driver.
- **macOS:** `UsbThermoLogger-macOS.dmg`: drag *USB Thermo Logger* to Applications. The app is not notarised: the
  first time, right-click it and choose **Open** (macOS 15: System Settings → Privacy & Security → Open Anyway).
- **Linux (Debian/Ubuntu):** `sudo apt install ./usb-thermo-logger_<version>_all.deb` (installs a udev rule, so
  no root is needed: any user logged in at the computer can read the sensors, and over SSH members of the
  `plugdev` group; replug the sensors afterwards). Other distributions: run `thermo_logger_gui.py` with Python 3
  and Tk, and install the rule: `sudo cp 70-usb-thermo-logger.rules /etc/udev/rules.d/ && sudo udevadm control --reload`.

## Use

The window shows every connected sensor with its latest values and reply bytes, and plots temperature (left
axis) and humidity (right axis, dashed) over time. Set the reading interval, the plot span, and press
**Log to CSV…** to write every reading to a file (`time, sensor, temperature_C, humidity_pct, raw`).
Sensors are told apart by their USB port.

**Names and offsets:** double-click a sensor to give it a name and a temperature or humidity offset (saved per
model and USB port). *Match temperature to* sets the offset so the sensor reads the same as a reference sensor
right now; let both settle side by side first. The plain TEMPer (0c45:7401) has its sensor inside the stick next
to its microcontroller and warms itself by a few °C (ours: about +3.5 °C after a few minutes in a USB hub):
a short USB extension cable away from the computer reduces this; an offset corrects the rest.

Command line:

```
thermo-logger-cli list                    # sensors found, with their keys and offsets
thermo-logger-cli read --raw              # one reading of each, with the reply bytes
thermo-logger-cli log -i 10 -o log.csv    # every 10 s until Ctrl-C
thermo-logger-cli set 7401@1-7.2 --name Bench --temperature-offset -3.5
```

## Protocol

The sensors have two HID interfaces: a keyboard (for the "type the value" mode) and a command interface. A
reading is the output report `01 80 33 01 00 00 00 00` on the command interface; the 8-byte reply holds
big-endian values from byte 2:

- **TEMPer (V1.4):** bytes 2–3 = temperature × 256 (signed).
- **TEMPerHUM (V1.0):** bytes 2–3 = temperature × 100; bytes 4–5 = Sensirion SHT1x 12-bit humidity ticks,
  RH = −2.0468 + 0.0367·n − 1.5955×10⁻⁶·n², with the SHT1x temperature correction (checked against a reference
  hygrometer).
- **TH1000iso (V1.5):** bytes 2–3 = internal temperature × 256; bytes 4–5 and 6–7 = the two thermocouple
  inputs, `0f ff` without a probe. The probe scale is not confirmed yet; readings with a probe are welcome.

## Hantek DSO-2250 oscilloscope (command line, early)

`dso2250/` captures both channels of a Hantek DSO-2250 USB oscilloscope and saves a CSV (time, volts and raw
ADC counts per channel, settings in `#` header lines) and a PNG plot. It needs Python 3, libusb-1.0 (present
on every Linux desktop) and, for the PNG, matplotlib. Tested on a real DSO-2250 with its 1 kHz calibration
signal (20 December 2026): both channels, 50 mV–2 V/div, 100 µs–1 ms/div, rising and falling CH1 triggers and
the pretrigger position. The command bytes follow the reverse-engineered protocol (OpenHantek's notes, the
malikalhack/Oscilloscope project) checked against Hantek's SDK library. CH2 triggers checked too. Not yet checked: the maximum-rate
settings (below 10 µs/div), EXT trigger, the absolute sample-rate accuracy, the 0 V level without `zero`.

The scope's USB chip (a Cypress FX2) needs firmware at every plug-in. We wrote our own, open firmware for it
(`dso2250/firmware/`, C for sdcc, MIT licence), written from a functional specification
(`dso2250/FIRMWARE-SPEC.md`) without vendor code; `capture` loads it by default. Its built image
`dso2250/firmware/dso2250_fw.hex` is in the repository; to rebuild it: `sudo apt install sdcc`, then `make` in
`dso2250/firmware/`. The firmware lives in the scope's RAM only, so unplugging the scope always returns it to
its factory state; the calibration EEPROM is only read, never written. Tested on the scope on 20 December 2026: the
1 kHz calibration square captured on both channels at 2 MS/s and 100 MS/s, triggering on CH1. Against Hantek's firmware
on the same signal and settings: the same levels (within 0.01 V), noise and timing.

Hantek's own firmware still works as a fallback (`--hantek`). It is not ours to distribute: extract it once
from your own copy of the Windows driver (`Dso2250x861.sys`, `DSO2250AMD641.sys` or `DSO2250IA641.sys`, in
Hantek's `DSO2250_Software.zip`), which writes `~/.config/usb-thermo-logger/dso2250_firmware.hex`. To switch
firmware, replug the scope first.

```
sudo cp 70-usb-thermo-logger.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules   # then replug
python3 -m dso2250 capture -t 20us -v 5                 # loads the firmware, captures, writes dso2250-<time>.csv/.png
python3 -m dso2250 zero -v 5                            # probes grounded: stores the 0 V level for this range
python3 -m dso2250 capture --simulate -t 200us          # offline: simulated RS-232 byte
python3 -m dso2250 firmware                             # load the firmware only, or say which one is running
python3 -m dso2250 extract /path/to/Driver/Dso2250x861.sys   # optional: Hantek's firmware, then use --hantek
```

Run from this folder. Options: `--vdiv2`, `--probe 10` (default; the supplied probes are x10), `--probe2` (CH2 if different), `--coupling ac`, `--trigger ch1|ch2|ext`,
`--slope rising|falling`, `--level` (V), `--pretrigger` (fraction), `--rate 10M` instead of `-t`,
`--normal` (fail instead of forcing a capture when nothing triggers). A record is 10240 samples per channel;
the maximum rate is taken as 100 MS/s per channel with both channels on.

## Building

Pushing a tag `vX.Y.Z` makes GitHub Actions build the installers (`.github/workflows/build.yml`);
`packaging/linux/build_deb.sh` builds the `.deb` locally. After editing `docs/MANUAL.md`, run
`tools/manual_pdf.sh` (needs pandoc and Chrome) to regenerate `docs/MANUAL.html` (shipped with the program)
and the PDF, and commit both.

## License

MIT

Not affiliated with or endorsed by any instrument manufacturer; product names are used only to state compatibility.
