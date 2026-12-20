/*
 * Open firmware for the Cypress FX2 (CY7C68013A) in the Hantek DSO-2250 USB oscilloscope.
 *
 * Written from the functional specification in ../FIRMWARE-SPEC.md (clean-room: no vendor code).
 * The FX2 only links USB to the FPGA: EP2 OUT (commands) and EP6 IN (status and samples) are
 * 16-bit slave FIFOs the FPGA serves itself. The CPU handles EP0 (standard and vendor requests),
 * the input relays (port E), the offset/trigger DAC (bit-banged on port C), the calibration
 * EEPROM (read only), the 1 kHz probe-calibration output (PC5) and the LEDs (PC6, PC7).
 *
 * Build: make (sdcc). Load: python3 -m dso2250 firmware.
 * SPDX-License-Identifier: MIT
 */
#include "fx2regs.h"

/* ------------------------------------------------------------------ descriptors */

#define VID 0x04B5
#define PID 0x2250

/* All descriptors in one block at a fixed, even address (SUDPTR needs word alignment).
 * Every descriptor has an even length, so every offset below is even too. */
#define D_DEVICE    0
#define D_QUALIFIER 18
#define D_CONF_HS   28
#define D_CONF_FS   60
#define D_STR0      92
#define D_STR1      96
#define D_STR2      150
#define D_END       168
#define DESC_ADDR   0x3E00

#define LO(w) ((w) & 0xFF)
#define HI(w) ((w) >> 8)
#define CONFIG(pkt) \
    9, 2, 32, 0, 1, 1, 0, 0xA0, 250,            /* config 1, bus powered, remote wakeup, 500 mA */ \
    9, 4, 0, 0, 2, 0xFF, 0x00, 0x00, 0,         /* interface 0, vendor class, 2 endpoints */ \
    7, 5, 0x02, 2, LO(pkt), HI(pkt), 0,         /* EP2 OUT bulk: commands to the FPGA */ \
    7, 5, 0x86, 2, LO(pkt), HI(pkt), 0          /* EP6 IN bulk: status and samples */
#define U16(c) c, 0

__code __at(DESC_ADDR) const BYTE desc[D_END] = {
    /* device */
    18, 1, 0x00, 0x02, 0, 0, 0, 64, LO(VID), HI(VID), LO(PID), HI(PID), 0x00, 0x00, 1, 2, 0, 1,
    /* device qualifier */
    10, 6, 0x00, 0x02, 0, 0, 0, 64, 1, 0,
    /* configurations: high speed (512-byte packets), full speed (64) */
    CONFIG(512),
    CONFIG(64),
    /* string 0: language list (US English) */
    4, 3, 0x09, 0x04,
    /* string 1: manufacturer, "ohlincha/usb-thermo-logger" (26 characters) */
    54, 3,
    U16('o'), U16('h'), U16('l'), U16('i'), U16('n'), U16('c'), U16('h'), U16('a'), U16('/'),
    U16('u'), U16('s'), U16('b'), U16('-'), U16('t'), U16('h'), U16('e'), U16('r'), U16('m'),
    U16('o'), U16('-'), U16('l'), U16('o'), U16('g'), U16('g'), U16('e'), U16('r'),
    /* string 2: product, "DSO-2250" */
    18, 3,
    U16('D'), U16('S'), U16('O'), U16('-'), U16('2'), U16('2'), U16('5'), U16('0'),
};

/* Internal RAM is both code and data on the FX2: descriptors can be patched through xdata. */
#define DESC_X ((volatile __xdata BYTE *)DESC_ADDR)

/* ------------------------------------------------------------------ state */

static volatile BYTE got_setup;     /* SUDAV seen */
static volatile BYTE got_suspend;   /* SUSP seen */
static volatile BYTE ticks;         /* +1 every 0.5 ms (Timer 2) */
static volatile BYTE activity;      /* a vendor request arrived since the last LED step */
static WORD led_count;              /* Timer 2 ticks to the next LED step */
static BYTE configuration;
static BYTE high_speed;             /* reported by request 0xB2 */
static BYTE remote_wakeup;
static BYTE buf[64];                /* EP0 OUT data of the current vendor request */

#define TIMER2_TICKS 1000           /* 2 MHz / 1000 = 2 kHz interrupts -> 1.000 kHz on PC5 */
#define LED_TICKS    1040           /* ~0.52 s per LED step */
#define LED_FIRST    2000           /* ~1 s for the first step */

/* ------------------------------------------------------------------ helpers */

static void delay_ms(WORD ms)
{
    BYTE t;
    while (ms--) {
        t = ticks;
        while ((BYTE)(ticks - t) < 2)
            ;
    }
}

static void delay_half_bit(void)    /* about 20 us at 24 MHz */
{
    BYTE n = 40;
    while (--n)
        ;
}

static void reset_ep6_fifo(void)
{
    FIFORESET = 0x80; SYNCDELAY;    /* NAK all */
    FIFORESET = 0x06; SYNCDELAY;    /* reset EP6 */
    FIFORESET = 0x00; SYNCDELAY;    /* release */
}

static WORD setup_word(BYTE i)
{
    return SETUPDAT[i] | ((WORD)SETUPDAT[i + 1] << 8);
}

/* Receive the OUT data stage of a vendor request into buf (bytes past 64 are dropped). */
static void receive_out(void)
{
    WORD len = setup_word(6), got = 0;
    BYTE n, i;
    for (i = 0; i < sizeof buf; i++)
        buf[i] = 0;
    while (got < len) {
        EP0BCH = 0;
        EP0BCL = 0;                 /* arm EP0 OUT */
        while (EP0CS & bmEPBUSY)
            ;
        n = EP0BCL;
        for (i = 0; i < n && got + i < sizeof buf; i++)
            buf[got + i] = EP0BUF[i];
        got += n;
        if (n < 64)
            break;
    }
}

/* ------------------------------------------------------------------ I2C EEPROM (read only) */

static BYTE i2c_wait(void)
{
    WORD t = 0;
    while (!(I2CS & bmDONE))
        if (++t == 0)
            return 0;
    return !(I2CS & bmBERR);
}

static BYTE i2c_send(BYTE b)
{
    I2DAT = b;
    return i2c_wait() && (I2CS & bmACK);
}

static void i2c_stop(void)
{
    WORD t = 0;
    I2CS |= bmSTOP;
    while ((I2CS & bmSTOP) && ++t)
        ;
}

/* Read n (1..64) bytes from EEPROM address addr into EP0BUF. Returns 0 on a bus error. */
static BYTE eeprom_read(WORD addr, BYTE n)
{
    BYTE wide = I2CS & bmID1;       /* boot ROM found a 16-bit address EEPROM at 0x51 */
    BYTE dev = wide ? 0x51 : 0x50;
    BYTE i;

    I2CS |= bmSTART;
    if (!i2c_send(dev << 1) || (wide && !i2c_send(HI(addr))) || !i2c_send(LO(addr)))
        goto fail;
    I2CS |= bmSTART;                /* repeated start */
    if (!i2c_send(dev << 1 | 1))
        goto fail;
    if (n == 1)
        I2CS |= bmLASTRD;
    i = I2DAT;                      /* dummy read starts the first byte */
    for (i = 0; i + 1 < n; i++) {
        if (!i2c_wait())
            goto fail;
        if (i + 2 == n)
            I2CS |= bmLASTRD;
        EP0BUF[i] = I2DAT;
    }
    if (!i2c_wait())
        goto fail;
    I2CS |= bmSTOP;
    EP0BUF[n - 1] = I2DAT;          /* read right after STOP: no extra byte on the bus */
    i = 0;
    while ((I2CS & bmSTOP) && ++i)
        ;
    return 1;
fail:
    i2c_stop();
    return 0;
}

/* ------------------------------------------------------------------ hardware actions */

/* Quad serial DAC (AD5304-style word): 2 address bits, PD = 0, LDAC = 1, 8 data bits, 4 zeros. */
static void dac_write(BYTE channel, BYTE value)
{
    WORD w = ((WORD)channel << 14) | 0x1000 | ((WORD)value << 4);
    BYTE i;
    PC2 = 1;                        /* SYNC high, then low: start of frame */
    delay_half_bit();
    PC2 = 0;
    delay_half_bit();
    for (i = 0; i < 16; i++) {
        PC0 = (w & 0x8000) ? 1 : 0;
        w <<= 1;
        PC1 = 1;
        delay_half_bit();
        PC1 = 0;                    /* the DAC samples DIN on the falling edge */
        delay_half_bit();
    }
}

static void set_dac(void)           /* request 0xB4 */
{
    delay_ms(15);                   /* let the relays from 0xB5 settle */
    PC0 = 0; PC1 = 0; PC2 = 0;
    dac_write(0, buf[5]);           /* A: trigger level */
    dac_write(1, buf[7]);           /* B: unused by the host (0) */
    dac_write(2, buf[3]);           /* C: CH2 offset */
    dac_write(3, buf[1]);           /* D: CH1 offset */
}

static void set_relays(void)        /* request 0xB5 */
{
    BYTE i;
    for (i = 1; i <= 7; i++) {
        IOE = buf[i];
        delay_ms(10);
    }
    IOE = 0x00;                     /* de-energise all coils */
}

static void begin_command(void)     /* request 0xB3 */
{
    reset_ep6_fifo();
    IOA |= 0x0B;                    /* PA0, PA1, PA3 high ... */
    PA0 = 0;                        /* ... and PA0 low again: a short strobe */
}

/* ------------------------------------------------------------------ requests */

static BYTE vendor_request(void)
{
    BYTE req = SETUPDAT[1];
    BYTE in = SETUPDAT[0] & 0x80;
    WORD addr, len;
    BYTE n, i;

    activity = 1;
    if (in) {
        switch (req) {
        case 0xA2:                  /* read calibration EEPROM */
            addr = setup_word(2);
            len = setup_word(6);
            while (len) {
                n = len > 64 ? 64 : len;
                while (EP0CS & bmEPBUSY)
                    ;
                for (i = 0; i < n; i++)
                    EP0BUF[i] = 0xCD;   /* shows up if the read fails */
                eeprom_read(addr, n);
                EP0BCH = 0;
                EP0BCL = n;
                addr += n;
                len -= n;
            }
            return 1;
        case 0xB2:                  /* link speed */
            EP0BUF[0] = high_speed;
            EP0BCH = 0;
            EP0BCL = 1;
            return 1;
        }
        return 0;
    }
    switch (req) {
    case 0xB3: receive_out(); begin_command(); return 1;
    case 0xB4: receive_out(); set_dac(); return 1;
    case 0xB5: receive_out(); set_relays(); return 1;
    case 0xB6:
        receive_out();
        PA0 = 0;
        reset_ep6_fifo();
        delay_ms(buf[0]);
        return 1;
    case 0xB7: case 0xB8: case 0xB9: case 0xBA: case 0xBB:
        receive_out();
        reset_ep6_fifo();
        delay_ms(buf[0]);
        return 1;
    }
    return 0;                       /* includes 0xA2 OUT: this firmware never writes the EEPROM */
}

static volatile __xdata BYTE *ep_cs(BYTE ep)
{
    switch (ep) {
    case 0x00: case 0x80: return &EP0CS;
    case 0x02: return &EP2CS;
    case 0x86: return &EP6CS;
    }
    return 0;
}

static BYTE send_descriptor(void)
{
    BYTE type = SETUPDAT[3], index = SETUPDAT[2];
    BYTE hs = USBCS & bmHSM;
    WORD at;
    switch (type) {
    case 1: at = D_DEVICE; break;
    case 6: at = D_QUALIFIER; break;
    case 2:
    case 7:
        if (index)
            return 0;
        /* current speed's configuration as type 2, the other speed's as type 7 */
        at = ((type == 2) == (hs != 0)) ? D_CONF_HS : D_CONF_FS;
        DESC_X[at + 1] = type;
        break;
    case 3:
        if (index == 0) at = D_STR0;
        else if (index == 1) at = D_STR1;
        else if (index == 2) at = D_STR2;
        else return 0;
        break;
    default:
        return 0;
    }
    at += DESC_ADDR;
    SUDPTRH = HI(at);
    SUDPTRL = LO(at);               /* the core sends min(wLength, descriptor length) */
    return 1;
}

static BYTE standard_request(void)
{
    BYTE rt = SETUPDAT[0], req = SETUPDAT[1];
    BYTE recipient = rt & 0x1F;
    BYTE value = SETUPDAT[2], ep = SETUPDAT[4];
    volatile __xdata BYTE *cs;

    switch (req) {
    case 0x00:                      /* GET_STATUS */
        EP0BUF[0] = 0;
        EP0BUF[1] = 0;
        if (recipient == 0) {
            EP0BUF[0] = remote_wakeup ? 2 : 0;      /* bus powered */
        } else if (recipient == 2) {
            if (!(cs = ep_cs(ep)))
                return 0;
            EP0BUF[0] = *cs & bmEPSTALL;
        } else if (recipient != 1) {
            return 0;
        }
        EP0BCH = 0;
        EP0BCL = 2;
        return 1;
    case 0x01:                      /* CLEAR_FEATURE */
    case 0x03:                      /* SET_FEATURE */
        if (recipient == 0 && value == 1) {
            remote_wakeup = req == 0x03;
            return 1;
        }
        if (recipient == 2 && value == 0) {
            if (!(cs = ep_cs(ep)))
                return 0;
            if (req == 0x03) {
                *cs |= bmEPSTALL;
            } else {
                *cs &= ~bmEPSTALL;
                TOGCTL = (ep & 0x0F) | ((ep & 0x80) >> 3);
                TOGCTL |= 0x20;     /* reset the data toggle */
            }
            return 1;
        }
        return 0;
    case 0x06:                      /* GET_DESCRIPTOR */
        return send_descriptor();
    case 0x08:                      /* GET_CONFIGURATION */
        EP0BUF[0] = configuration;
        EP0BCH = 0;
        EP0BCL = 1;
        return 1;
    case 0x09:                      /* SET_CONFIGURATION */
        if (value > 1)
            return 0;
        configuration = value;
        high_speed = (USBCS & bmHSM) ? 1 : 0;
        EP6AUTOINLENH = high_speed ? 0x02 : 0x00; SYNCDELAY;
        EP6AUTOINLENL = high_speed ? 0x00 : 0x40; SYNCDELAY;
        return 1;
    case 0x0A:                      /* GET_INTERFACE */
        EP0BUF[0] = 0;
        EP0BCH = 0;
        EP0BCL = 1;
        return 1;
    case 0x0B:                      /* SET_INTERFACE: only alternate 0 */
        return value == 0 && ep == 0;
    }
    return 0;
}

static void handle_setup(void)
{
    BYTE kind = SETUPDAT[0] & 0x60;
    BYTE ok = 0;
    if (kind == 0x00)
        ok = standard_request();
    else if (kind == 0x40)
        ok = vendor_request();
    if (!ok)
        EP0CS |= bmEPSTALL;
    EP0CS |= bmHSNAK;               /* status stage, only after the work is done */
}

/* ------------------------------------------------------------------ interrupts */

void timer2_isr(void) __interrupt(5)
{
    TF2 = 0;
    PC5 = !PC5;                     /* probe-calibration square wave */
    ticks++;
    if (--led_count == 0) {
        led_count = LED_TICKS;
        if (activity) {             /* host talking: blink PC6 */
            PC6 = !PC6;
            PC7 = 1;
        } else {                    /* idle: blink PC7 */
            PC7 = !PC7;
            PC6 = 1;
        }
        activity = 0;
    }
}

void resume_isr(void) __interrupt(6)
{
    RESI = 0;
}

void usb_isr(void) __interrupt(8)
{
    BYTE f = USBIRQ;
    EXIF &= ~bmUSBINT;
    USBIRQ = f;                     /* write 1 to clear */
    if (f & bmSUDAV)
        got_setup = 1;
    if (f & bmSUSP)
        got_suspend = 1;
    if (f & bmURES)
        configuration = 0;
}

/* ------------------------------------------------------------------ start */

static void init(void)
{
    /* Start from a known interrupt state, also when loaded over a running firmware. */
    EA = 0;
    IE = 0;
    EIE = 0;
    INTSETUP = 0;                   /* no autovectoring: one USB handler at 0x0043 */
    USBIE = 0;
    EPIE = 0;
    USBIRQ = 0xFF;
    EPIRQ = 0xFF;
    EXIF &= ~bmUSBINT;

    CPUCS = 0x0A;                   /* 24 MHz, CLKOUT on */
    CKCON &= ~0x07;                 /* no MOVX stretch */
    IFCONFIG = 0x43; SYNCDELAY;     /* external IFCLK, synchronous slave FIFOs */
    EP2CFG = 0xA0; SYNCDELAY;       /* OUT bulk 512 x4 */
    EP4CFG = 0x00; SYNCDELAY;
    EP6CFG = 0xE0; SYNCDELAY;       /* IN bulk 512 x4 */
    EP8CFG = 0x00; SYNCDELAY;
    FIFORESET = 0x80; SYNCDELAY;
    FIFORESET = 0x02; SYNCDELAY;
    FIFORESET = 0x06; SYNCDELAY;
    FIFORESET = 0x00; SYNCDELAY;
    PINFLAGSAB = 0xE6; SYNCDELAY;   /* FLAGA = EP6 PF, FLAGB = EP6 full */
    PINFLAGSCD = 0xF8; SYNCDELAY;   /* FLAGC = EP2 empty */
    PORTACFG |= 0x40; SYNCDELAY;    /* PA7 = SLCS */
    FIFOPINPOLAR = 0x00; SYNCDELAY;
    IOA &= ~0x01;                   /* PA0 low */
    OEA |= 0x0F;                    /* PA0-PA3 outputs */
    EP2FIFOCFG = 0x01; SYNCDELAY;
    EP2FIFOCFG = 0x11; SYNCDELAY;   /* AUTOOUT, 16 bit */
    EP6FIFOCFG = 0x09; SYNCDELAY;   /* AUTOIN, 16 bit */
    PORTCCFG = 0x00;
    PORTECFG = 0x00;
    IOC = 0xC0;                     /* LEDs off, DAC lines and CAL low */
    IOE = 0x00;                     /* relay coils off */
    OEC = 0xFF;
    OEE = 0xFF;
    I2CTL |= bm400KHZ;
    high_speed = 0;

    led_count = LED_FIRST;
    RCAP2H = HI(65536UL - TIMER2_TICKS);
    RCAP2L = LO(65536UL - TIMER2_TICKS);
    TH2 = RCAP2H;
    TL2 = RCAP2L;
    T2CON = 0x04;                   /* auto-reload, running, CLKOUT/12 */
    ET2 = 1;

    USBIE = bmSUDAV | bmSUTOK | bmSUSP | bmURES | bmHSGRANT;
    EUSB = 1;
    ERESI = 1;
    EA = 1;
}

static void renumerate(void)
{
    /* Always disconnect, also when an earlier firmware had already renumerated (RENUM = 1):
     * the host then reads this firmware's descriptors. */
    USBCS |= bmDISCON | bmRENUM;
    delay_ms(1500);
    USBIRQ = 0xFF;
    EPIRQ = 0xFF;
    EXIF &= ~bmUSBINT;
    got_setup = 0;
    got_suspend = 0;
    USBCS &= ~bmDISCON;
}

void main(void)
{
    init();
    renumerate();
    for (;;) {
        if (got_setup) {
            got_setup = 0;
            handle_setup();
        }
        if (got_suspend) {
            got_suspend = 0;
            WAKEUPCS |= bmWU | bmWU2;   /* clear old wakeup flags */
            SUSPEND = 1;
            PCON |= 0x01;               /* idle until resume */
            __asm nop; nop; nop; nop; nop; nop; nop; __endasm;
        }
    }
}
