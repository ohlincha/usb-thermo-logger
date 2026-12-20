# STATUS (USB Thermo Logger + DSO-2250), 2026-12-20

- Done: DSO-2250 works on niobium with Hantek's firmware (branch dso2250): CAL 1 kHz on CH1+CH2, CH1 and CH2 triggers, 10 mV-5 V/div swept.
- Done: our own open FX2 firmware (dso2250/firmware/, sdcc, clean-room from FIRMWARE-SPEC.md); `capture` loads it by default, `--hantek` = fallback. Checked in the ucsim simulator (descriptors, HS/FS, relays 7x10 ms, EEPROM path); 14 unit tests OK.
- Done: "CH2 bug" is not a relay/gain mapping fault: CH2 reads exactly 10x CH1 on every range, each CH2 relay/gain switches like CH1 -> CH2 probe most likely on x1. Added `--probe2`.
- Blocked (Andy): REPLUG the scope (niobium port 1-12): a test load over the running Hantek firmware left it unresponsive. Then check the CH2 probe switch (x10) or use `--probe2 1`.
- Next: after the replug: `python3 -m dso2250 capture -t 500us -v 0.05 --trigger ch1|ch2 --level 1` with our firmware, compare with `--hantek` (replug between); then merge to main.
- Next: untested: <10 us/div (max rate), EXT trigger, absolute rate accuracy; spec section 8 logic-analyser checks (PA1/PA3, DAC timing, relay hold).
