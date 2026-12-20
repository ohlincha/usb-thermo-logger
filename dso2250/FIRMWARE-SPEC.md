# Hantek DSO-2250: FX2 firmware functional specification

Status: phase 1 of a clean-room re-implementation (2026-12-20). This document describes
what the scope's Cypress FX2 (CY7C68013A) firmware must do so that the host code in this
folder (`scope.py`, `libusb.py`) works unchanged. It was written for interoperability
(EU Directive 2009/24/EC, art. 6). It contains no vendor code, listings or copied data
tables, only interface facts: register addresses, pin assignments, request codes, timings.

Register names follow the Cypress EZ-USB FX2 Technical Reference Manual (TRM) and `fx2regs.h`
in fx2lib. "Checked" means it was confirmed on the real scope; anything else is from analysis
and should be checked with a logic analyser (section 8).

## 1. Overview

- The FX2 does **not** process sample data. EP2 OUT (commands) and EP6 IN (status and samples)
  are configured as **slave FIFOs, 16 bits wide, AUTOOUT/AUTOIN**. The FPGA reads commands
  straight from the EP2 FIFO and writes data straight into the EP6 FIFO, clocked by an IFCLK it
  supplies itself. The CPU never touches these packets.
- The CPU does only:
  - the USB control endpoint (standard requests and a few vendor requests),
  - EP6 FIFO resets and a strobe to the FPGA before each command,
  - the input relays (port E),
  - a quad serial DAC (offsets and trigger level) bit-banged on port C,
  - the calibration EEPROM over I2C,
  - a 1 kHz probe-calibration square wave and two status LEDs from a timer interrupt.
- **FPGA configuration: none from the firmware or the host.** Nothing in the firmware or in the
  host protocol carries a bitstream, and the vendor SDK has no function for loading one. The
  FPGA must configure itself from on-board memory at power-up. The plan does not need to change.
  (Still worth confirming by looking at the board for a config flash next to the FPGA; section 8.)
- No GPIF waveforms are used.

## 2. Boot and load

- Cold device (EEPROM "C0" boot record): VID 0x04B4, PID 0x2250, DID 0x0000. The EEPROM holds
  only the C0 record (bytes 0x00-0x07) and calibration data (from 0x08), no firmware. The host
  loads the firmware into internal RAM with the boot ROM's 0xA0 request (CPUCS reset, write, release).
- The firmware must fit in and run from internal program/data RAM (0x0000-0x3FFF on the
  CY7C68013A). The vendor image is under 5 KB, starting at 0x0000.
- On start, if `USBCS.RENUM` is 0 (it is after a RAM load), the firmware sets `DISCON` and
  `RENUM`, waits about 1.5 s, clears pending USB interrupt requests (`USBIRQ`, `EPIRQ`,
  `EXIF.USBINT`) and clears `DISCON`. The device then re-enumerates with its own
  descriptors as 04B5:2250. The host waits up to 8 s for it (`upload_firmware`), so anything from
  about 0.5 s to 3 s is fine.
- From then on, `USBCS.RENUM` = 1: the firmware handles all control requests itself.

## 3. USB interface

### 3.1 Descriptors

Device descriptor:

| Field | Value |
|---|---|
| bcdUSB | 0x0200 |
| class / subclass / protocol | 0 / 0 / 0 |
| bMaxPacketSize0 | 64 |
| idVendor / idProduct | 0x04B5 / 0x2250 |
| bcdDevice | 0x0000 |
| iManufacturer / iProduct / iSerialNumber | 1 / 2 / 0 |
| bNumConfigurations | 1 |

Device qualifier: bcdUSB 0x0200, class 0/0/0, bMaxPacketSize0 64, one other-speed configuration.

One configuration (value 1, no string), bus powered, remote wakeup supported (attributes 0xA0),
bMaxPower 500 mA. One interface (number 0, alternate 0, vendor class 0xFF/0x00/0x00, no string)
with two endpoints:

| Endpoint | Type | High speed | Full speed | Use |
|---|---|---|---|---|
| 0x02 OUT | bulk | 512 | 64 | commands to the FPGA |
| 0x86 IN | bulk | 512 | 64 | status and sample data from the FPGA |

Strings: language 0x0409; string 1 (manufacturer) "ODM" (the vendor pads it with spaces);
string 2 (product) "DSO-2250". The host does not read the strings. Our firmware may use its own
manufacturer string, but keep the product string so that people can identify the device.

High speed and full speed must both work: serve the high-speed configuration as the current one
and the full-speed one as the other-speed configuration, and swap them when the host grants
full speed only (on USB reset and on the HISPEED interrupt). Serve the other-speed
configuration with descriptor type 7 (the vendor firmware leaves it as 2; type 7 is correct).

### 3.2 Standard requests

Standard chapter-9 handling: GET_STATUS (device: self-powered 0, remote-wakeup flag; endpoint:
halt bit), CLEAR_FEATURE / SET_FEATURE (remote wakeup, endpoint halt with data-toggle reset),
GET_DESCRIPTOR (device, configuration, string, device qualifier, other-speed configuration),
GET/SET_CONFIGURATION, GET/SET_INTERFACE (only alternate 0 exists). Unknown requests stall EP0.

On SET_CONFIGURATION:

- at high speed: `EP6AUTOINLEN` = 512 and the "high speed" flag = 1;
- at full speed: `EP6AUTOINLEN` = 64 and the flag = 0.

The flag is cleared at init and is reported by vendor request 0xB2.

### 3.3 Vendor requests

All use bmRequestType 0x40 (OUT) or 0xC0 (IN), recipient device; wIndex is ignored.
For OUT requests the firmware arms EP0 (`EP0BCH`=0, `EP0BCL`=0), waits until `EP0CS.BUSY`
clears, takes the data from `EP0BUF`, does the work, and only then clears `HSNAK` (so the
status stage completes after the work is done). The host's control timeout is 500 ms. Every
vendor request also marks "host activity" for the LED (section 6).

| bRequest | Dir | wValue | Data | Used by host | Action |
|---|---|---|---|---|---|
| 0xA2 | IN/OUT | EEPROM address | up to wLength | yes (IN) | Read/write calibration EEPROM (3.4) |
| 0xB2 | IN | 0 | 1 byte returned | yes | Return the high-speed flag: 0x01 high speed, 0x00 full speed. The host asks for 10 bytes and accepts the 1-byte short reply. **Checked: returns 01.** |
| 0xB3 | OUT | 0 | 10 bytes (ignored) | yes, before every bulk command | "Begin command": reset the EP6 FIFO, then strobe the FPGA (3.5) |
| 0xB4 | OUT | 0 | 17 bytes | yes | Set the offset/trigger DAC (5.3) |
| 0xB5 | OUT | 0 | 17 bytes | yes | Set the input relays (5.2) |
| 0xB6 | OUT | 0 | ≥ 1 byte | no | Drive PA0 low, reset the EP6 FIFO, then wait data[0] ms |
| 0xB7-0xBB | OUT | 0 | ≥ 1 byte | no | Reset the EP6 FIFO, then wait data[0] ms |
| other | | | | | stall EP0 |

0xB6-0xBB are not used by our host; implementing them as above keeps behaviour identical for
other host software (for example the vendor DLL). 0xA3 (external RAM access) is **not**
supported by the vendor firmware (it stalls) and is not needed.

The payload of 0xB3 is ignored. The host sends 0x0F,0x03,0x03,0x03 and six zeros.

### 3.4 Request 0xA2: EEPROM

- I2C address: 0x51 with a two-byte (high, low) memory address if the boot ROM found a 16-bit
  address EEPROM (`I2CS.ID1` = 1); otherwise 0x50 with a one-byte memory address.
- IN: for wLength bytes from address wValue, in pieces of at most 64 bytes: write the memory
  address, repeated-start read of the piece into `EP0BUF`, then send the piece. (The vendor fills
  `EP0BUF` with 0xCD first, so a failed read shows 0xCD.)
- OUT: for each 64-byte piece received, write it **one byte at a time**: address + data byte,
  stop, then poll the EEPROM (address-write until it ACKs) before the next byte. Byte-wise
  writing avoids page-boundary problems on any EEPROM size.
- I2C at 400 kHz (`I2CTL.400KHZ` = 1). Interrupt-driven or polled I2C are both fine.
- Layout (interface facts the host relies on): 0x00-0x07 the C0 boot record; from 0x08,
  72 bytes of calibration = 2 channels × 9 voltage ranges × (two 16-bit big-endian values). The
  host reads them with wValue 0x0008, wLength 72. **Checked** on the real scope.
- The firmware must never write the EEPROM on its own.

### 3.5 Request 0xB3: begin command

In this order:

1. Receive the 10-byte payload (ignored).
2. Reset the EP6 FIFO: `FIFORESET` = 0x80 (NAK all), 0x06 (EP6), 0x00, with a sync delay
   after each write. Any stale status/sample data in EP6 is discarded, so the next IN data comes
   from the command that follows.
3. Set PA0, PA1 and PA3 high (PA2 is not touched), then drive PA0 low again. The FPGA sees a
   short high pulse on PA0 (about 0.3-0.5 µs at a 24 MHz CPU clock), and PA1 and PA3 stay high
   from then on. Function presumably "start of command / reset command parser" (PA0) and
   "enable" (PA1, PA3); see section 8.
4. Complete the status stage.

The host then sends 0xB2 (IN) and one bulk OUT packet on EP2 (`scope.py: cmd()`).

## 4. FX2 configuration (init)

Do this once at start, before re-enumeration. Insert a SYNCDELAY (3-4 NOPs, or fx2lib's
`SYNCDELAY`) after each FIFO/endpoint register write, as the TRM requires.

| Register | Value | Meaning |
|---|---|---|
| CPUCS | 0x0A | CPU 24 MHz, CLKOUT pin enabled. Timings below assume 24 MHz; at 48 MHz scale the loops. |
| IFCONFIG | 0x43 | IFCLK from the IFCLK pin (supplied by the FPGA), not inverted, IFCLK output off, synchronous, slave-FIFO mode |
| EP2CFG | 0xA0 | valid, OUT, bulk, 512 bytes, quad-buffered |
| EP4CFG | 0x00 | off |
| EP6CFG | 0xE0 | valid, IN, bulk, 512 bytes, quad-buffered |
| EP8CFG | 0x00 | off |
| FIFORESET | 0x80, 0x02, 0x06, 0x00 | NAK all, reset EP2, reset EP6, release |
| PINFLAGSAB | 0xE6 | FLAGA = EP6 programmable-level flag, FLAGB = EP6 full |
| PINFLAGSCD | 0xF8 | FLAGC = EP2 empty, FLAGD = EP8 full (unused: PA7 is SLCS) |
| PORTACFG | bit 6 set | PA7 = SLCS (slave chip select input) |
| FIFOPINPOLAR | 0x00 | all FIFO strobes and flags active low |
| OEA | bits 0-3 set | PA0-PA3 outputs |
| EP2FIFOCFG | 0x11 (written 0x01 first) | AUTOOUT, 16-bit |
| EP6FIFOCFG | 0x09 | AUTOIN, 16-bit |
| PORTCCFG, PORTECFG | 0x00 | port C, port E plain I/O |
| OEC, OEE | 0xFF | port C and port E all outputs |
| I2CTL | bit 0 set | 400 kHz |
| CKCON | low 3 bits 0 | no MOVX stretch |

Not written (left at reset values): REVCTL (so EP2 OUT buffers arm automatically after a
reset; if you set REVCTL bits, you must arm EP2 yourself with OUTPKTEND), EPxFIFOPF,
EP2/EP6 AUTOINLEN at init (EP6 AUTOINLEN is set at SET_CONFIGURATION), GPIF registers.

Then: PA0 low, high-speed flag 0, PC6 high (LED off), Timer 2 started (section 6), interrupts:
USB (SUDAV, SUTOK, SUSPEND, USB reset, HISPEED) through the autovector (`INTSETUP` AV2EN and
AV4EN), resume interrupt, I2C (if interrupt-driven), Timer 2, global enable. Then re-enumerate
(section 2). Suspend/resume: standard (enter suspend on the SUSPEND interrupt, wake on resume
or remote wakeup).

## 5. Hardware connections

### 5.1 Pin map

| FX2 pin(s) | Direction | Function |
|---|---|---|
| PB0-PB7, PD0-PD7 | bidirectional | FD[15:0] slave-FIFO data bus to the FPGA (PB = FD[7:0], PD = FD[15:8]) |
| IFCLK | in | FIFO clock from the FPGA (frequency unknown, section 8) |
| RDY0 / RDY1 | in | SLRD / SLWR from the FPGA |
| CTL0 / CTL1 / CTL2 | out | FLAGA (EP6 programmable level) / FLAGB (EP6 full) / FLAGC (EP2 empty) |
| PA2 | in | SLOE |
| PA4, PA5 | in | FIFOADR0, FIFOADR1 (EP2 = 00, EP6 = 10) |
| PA6 | in | PKTEND |
| PA7 | in | SLCS |
| PA0 | out | command strobe to the FPGA (high pulse in 0xB3), low at init |
| PA1, PA3 | out | set high by the first 0xB3, never cleared (to check) |
| PC0 | out | DAC serial data (DIN) |
| PC1 | out | DAC serial clock (SCLK) |
| PC2 | out | DAC frame sync (SYNC) |
| PC3, PC4 | out | not used by the firmware |
| PC5 | out | probe-compensation square wave, about 1 kHz (CAL terminal) |
| PC6, PC7 | out | status LEDs, active low (two LEDs or one two-colour LED) |
| PE0-PE7 | out | relay drivers (5.2) |
| SCL, SDA | I2C | calibration EEPROM |
| CLKOUT | out | 24 MHz (enabled by CPUCS; possibly unused on the board) |

Byte order on the 16-bit bus: the first byte of a USB packet is FD[7:0], the second FD[15:8].
In the sample stream each 16-bit word is one sample pair: the first byte (FD[7:0]) is CH2,
the second (FD[15:8]) is CH1 (as `split_channels()` in `scope.py` expects).

### 5.2 Input relays (request 0xB5)

The 17-byte payload: bytes 1-7 are written to port E (IOE) one after another, each held for
about 9.3 ms, and then IOE is set to 0x00. Byte 0 and bytes 8-16 are ignored.

The host sends, for each relay, either "only bit n high" or "all bits but n high":

| Byte | Port E bit | Relay (host meaning) |
|---|---|---|
| 1 | PE2 | CH1 attenuator, ranges below 1 V/div |
| 2 | PE3 | CH1 attenuator, ranges below 100 mV/div |
| 3 | PE1 | CH1 AC/DC coupling |
| 4 | PE5 | CH2 attenuator, below 1 V/div |
| 5 | PE6 | CH2 attenuator, below 100 mV/div |
| 6 | PE4 | CH2 AC/DC coupling |
| 7 | PE0 | trigger source external / internal |

PE7 is never selected alone, so it is probably the common return of latching relays: "bit n
low, others high" drives current through coil n one way, "bit n high, others low" the other
way. Writing 0x00 at the end de-energises all coils. The firmware does not interpret the bytes;
it must only output them in order, with the hold time and the final 0x00. Hold time: the
vendor loop takes 9.3 ms per byte at 24 MHz (about 65 ms for the whole request). Use 10 ms
per byte unless a measurement shows a shorter time is safe.

### 5.3 Offset and trigger DAC (request 0xB4)

A quad serial DAC on PC0-PC2. The 17-byte payload is used as follows (only the odd bytes):

| Payload byte | Host meaning | DAC channel (address bits) | Order sent |
|---|---|---|---|
| 5 | trigger level | A (00) | 1st |
| 7 | (host sends 0) | B (01) | 2nd |
| 3 | CH2 offset, low byte | C (10) | 3rd |
| 1 | CH1 offset, low byte | D (11) | 4th |

Bytes 0, 2, 4, 6 (high nibbles and prefixes) and 8-16 are ignored: the DAC gets 8-bit
values. (The calibration values in the EEPROM all fit in 8 bits, so this works.)

Sequence:

1. Receive the payload, then wait 15 ms (lets the relays from 0xB5 settle).
2. Drive PC0, PC1 and PC2 low.
3. For each of the four channels, send one 16-bit word, most significant bit first:
   `word = (address << 14) | (0 << 13) | (1 << 12) | (value << 4)`, i.e. the top nibble is
   0x1, 0x5, 0x9, 0xD for channels A-D, then the 8-bit value, then four zero bits.
   The bit layout (2 address bits, power-down = 0, load-immediately = 1, 8 data bits, 4 don't-care)
   matches the Analog Devices AD5304 family; the actual part is to be confirmed (section 8).
4. Framing of each word: drive SYNC (PC2) high for at least one half-bit time, then low; then
   16 bits, each: put the bit on PC0 and raise SCLK (PC1), wait, drop SCLK (the DAC samples on
   the falling edge), wait. SYNC stays low after the 16th bit until the next word's high pulse.
5. The vendor half-bit time is about 220 µs (a whole request takes about 45 ms). This is far
   slower than such DACs need; anything with half-bit times of 1 µs or more is safe. Keep the
   data stable across the falling edge.

### 5.4 Bulk commands to the FPGA (EP2) and data from the FPGA (EP6)

- The firmware passes EP2 packets to the FPGA through the slave FIFO unchanged (AUTOOUT) and
  does not parse them. The host commands (`scope.py`) are 2-10 bytes, always an even
  number. The FPGA sees FLAGC (EP2 empty) go inactive and reads the words with SLRD/SLOE at
  FIFOADR = 00.
- The FPGA writes status and sample words into EP6 with SLWR at FIFOADR = 10. With AUTOIN, a
  packet goes to the host when `EP6AUTOINLEN` bytes (512 at high speed, 64 at full speed) are in
  the FIFO, or earlier if the FPGA pulses PKTEND. FLAGB (EP6 full) tells the FPGA to wait.
- The host reads 512-byte bulk transfers: one status packet after commands 0x04/0x06
  (`state()`), one drained packet after 0x09, and 20480 bytes (10240 sample pairs) after 0x05.
- The 0xB3 FIFO reset before every command keeps the stream aligned: nothing the FPGA wrote
  earlier can show up in the reply to the next command.

## 6. Timer 2: CAL output and LEDs

Timer 2 counts CLKOUT/12 (2 MHz at 24 MHz). The interrupt reloads TH2:TL2 so that it fires
every 989 ticks (about 0.495 ms; the first period is 7 ticks shorter). On each interrupt:

1. Toggle PC5. The result is a square wave of about 1.00 kHz on the CAL terminal.
   **Checked**: both probes on CAL measure 1000.2 Hz with our host code.
2. Count interrupts. After about 1055 interrupts (about 0.52 s; the first interval after
   start is about 2055, about 1 s):
   - if any vendor request arrived since the last interval: toggle PC6 and drive PC7 high (off);
   - otherwise: toggle PC7 and drive PC6 high (off);
   - then clear the activity mark.

So when the scope is idle, the PC7 LED blinks at about 1 Hz (most likely the red blinking Andy
saw). While a host program talks to the scope, the PC6 LED blinks instead. Which colour is on
which pin has to be checked by looking at the LED.

The CAL frequency should be accurate to about 1% (it is used to compensate probes, not to
calibrate time). A free-running timer with automatic reload is simpler and gives exactly
1.000 kHz: for example, reload every 1000 ticks (0.5 ms).

## 7. Order of operations seen from the host (`scope.py`)

1. Load firmware (0xA0, boot ROM) and wait for 04B5:2250 after re-enumeration.
2. `configure()`: every bulk command is 0xB3 (begin) → 0xB2 (speed) → bulk OUT EP2.
   Command 0x09 is followed by one 512-byte read from EP6. Then 0xB5 (relays), 0xA2 IN at
   0x0008 (72 bytes calibration), 0xB4 (DAC), and the arming commands again.
3. `acquire()`: commands 0x03, 0x04; then poll with 0x04 and 0x06 plus 0xB2 and a 512-byte EP6
   read (state byte, trigger point); 0x02 forces a trigger; at state 3 command 0x05, then 0xB2
   and EP6 reads until 20480 bytes have arrived.

The firmware's own work in this sequence is only: FIFO reset and PA strobe (0xB3), speed flag
(0xB2), relays (0xB5), EEPROM (0xA2), DAC (0xB4). The FPGA does everything else.

## 8. Open questions and hardware checks

With the Saleae Logic 8 (100 MS/s digital) on the FX2 pins, vendor firmware running, during
one `python3 -m dso2250 capture`:

1. **PA0, PA1, PA3** around each 0xB3: confirm the PA0 pulse width (vendor ≈ 0.3-0.5 µs) and that
   PA1/PA3 go high at the first 0xB3. Find out what PA1/PA3 are at power-up (IOA reset value) and
   whether the FPGA needs them low first. If our firmware drives them low at init, nothing
   changes after the first 0xB3, but check that the FPGA does not react.
2. **PC0-PC2** during 0xB4: confirm the 4 × 16-bit frames, SCLK falling-edge sampling and the
   SYNC pulse. Identify the DAC chip from its marking (AD5304/AD5314/AD5324 or similar) and
   check its minimum SYNC-high and SCLK timings.
3. **PE0-PE7** during 0xB5: confirm the 7 bytes, the 9.3 ms hold and the final 0x00; check
   that the relays click once each. Measure the coil current to choose the minimum safe hold time.
4. **IFCLK**: its frequency and whether it runs all the time (it may be faster than the
   Saleae can resolve; then just confirm it is present). The firmware does not depend on it.
5. **SLRD/SLWR/SLOE/FIFOADR/PKTEND/SLCS** during a command and a 20480-byte read: confirm the
   FPGA uses EP2 at address 00 and EP6 at 10, and whether it uses PKTEND for the 512-byte status
   reply. The firmware only has to configure the FIFOs as in section 4.
6. **PC5** on the CAL terminal (already 1000 Hz by capture) and **PC6/PC7** to the LED colours.
7. **FPGA configuration**: look at the board for the FPGA part and a config flash beside it
   (for example an Altera EPCS or Xilinx PROM), to confirm that the FPGA is configured by the
   hardware alone. Nothing in the firmware or the protocol loads it.
8. **CLKOUT**: whether anything on the board uses the 24 MHz CLKOUT (if not, it can be turned off;
   keep it on to be safe).
9. Whether `EP6FIFOPF` (FLAGA level) matters to the FPGA: the vendor firmware leaves it at the
   reset value, so do the same.

Hardware checks done on 2026-12-20 (vendor firmware, read-only): 0xB2 returns 0x01 at high
speed; 0xA2 reads the C0 record at 0x00 and 72 calibration bytes at 0x08; CAL is 1000 Hz on
both channels.

Found on 2026-12-20 (phase 2): loading a new image with 0xA0 (CPUCS hold, write, release) while the
vendor firmware was running left the scope unresponsive (no descriptors) until a replug. Load only into a
cold device (04b4:2250). With both probes on CAL, CH2 read 10x larger than CH1 on every range while each
relay and gain code switched CH2 exactly as CH1: most likely the CH2 probe is at x1 (to check), not a relay or gain
mapping fault.

## 9. Notes for the implementation (phase 2)

- sdcc + fx2lib cover everything: `fx2regs.h`, autovector setup, `SYNCDELAY`, `delay()`,
  I2C/EEPROM helpers, and a standard-request handler with a vendor-request hook.
- Size is not an issue: the vendor firmware is under 5 KB of the 16 KB internal RAM.
- Keep the vendor timings unless a check shows they can be shortened, and always complete each
  OUT vendor request's work before ending its status stage.
- Testing: load the new image with the existing `upload_firmware()` (environment variable
  `DSO2250_FIRMWARE=/path/to/our.hex`). A replug restores the cold boot loader, so a failed
  image cannot brick the scope.
