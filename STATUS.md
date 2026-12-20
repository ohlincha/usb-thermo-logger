# STATUS (USB Thermo Logger + DSO-2250), 2026-12-20

- Done: DSO-2250 works on niobium (branch dso2250): CAL wave captured on CH1, triggered, 1.02 ms period, ~0.21 V at the input (x10 probe -> ~2.1 Vpp).
- Done: fixes from Hantek's SDK library (private/, never published): gain codes, attenuator relays, sample-rate bits, channel select (2 = both), pretrigger direction.
- Done: tested 50 mV-2 V/div, 100 us-1 ms/div, CH1 rising/falling trigger, pretrigger 0.1/0.5; 11 unit tests OK.
- Next (Andy): set the probe switch (x1, or pass --probe 10); ground both inputs once and run `python3 -m dso2250 zero -v <V/div>` per range used.
- Next: untested: <10 us/div (max rate), CH2/EXT trigger, absolute rate accuracy; probe compensation (CAL edges show droop/overshoot); then merge to main.
