# Open FX2 firmware for the Hantek DSO-2250.  Needs sdcc (Debian: sudo apt install sdcc).
# make            -> dso2250_fw.hex (Intel HEX for the FX2 boot loader, loaded into internal RAM)
# make SDCC=~/opt/sdcc/usr/bin/sdcc   for a copy unpacked without root

SDCC    ?= sdcc
PACKIHX ?= $(dir $(shell command -v $(SDCC)))packihx
# Code 0x0000-0x2FFF, (unused) xdata 0x3000-0x3DFF, descriptors at 0x3E00 (see dso2250_fw.c)
CFLAGS  = -mmcs51 --std-c11 --opt-code-size --code-size 0x3000 \
          --xram-loc 0x3000 --xram-size 0x0E00 --iram-size 0x100

dso2250_fw.hex: dso2250_fw.ihx
	$(PACKIHX) $< > $@

dso2250_fw.ihx: dso2250_fw.c fx2regs.h
	$(SDCC) $(CFLAGS) -o $@ dso2250_fw.c

clean:
	rm -f *.ihx *.lk *.lst *.map *.mem *.rel *.rst *.sym *.asm *.lnk

.PHONY: clean
