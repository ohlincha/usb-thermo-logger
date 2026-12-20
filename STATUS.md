# STATUS (USB Thermo Logger + DSO-2250), 2026-12-20

- Done: DSO-2250 firmware extracted from Hantek's driver (Dso2250x861/AMD641/IA641.sys; same 4620-byte image in all) into private/ (gitignored, never published).
- Done: `dso2250/` (branch dso2250): extractor, own libusb (ctypes) firmware upload, capture both channels -> CSV + PNG, zero, --simulate; 11 unit tests OK.
- Blocked: no hardware test yet; the scope was not plugged into niobium or beryllium on 12-20.
- Next (Andy): plug the scope in, then from temper/: `python3 -m dso2250 extract <path>/Dso2250x861.sys && python3 -m dso2250 capture -t 20us -v 5` (udev rule: see README).
- Next: check on hardware the UNVERIFIED parts (rates below 100 MS/s, calibration slots other than 5 V/div, trigger alignment); then merge to main.
