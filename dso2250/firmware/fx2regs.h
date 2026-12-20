/* Minimal Cypress EZ-USB FX2 (CY7C68013A) register map: only what dso2250_fw.c uses.
 * Addresses from the EZ-USB FX2 Technical Reference Manual (register summary, ch. 15).
 * SPDX-License-Identifier: MIT
 */
#ifndef FX2REGS_H
#define FX2REGS_H

typedef unsigned char BYTE;
typedef unsigned int WORD;

#define XREG(addr) (*(volatile __xdata BYTE *)(addr))

/* General configuration */
#define CPUCS          XREG(0xE600)
#define IFCONFIG       XREG(0xE601)
#define PINFLAGSAB     XREG(0xE602)
#define PINFLAGSCD     XREG(0xE603)
#define FIFORESET      XREG(0xE604)
#define FIFOPINPOLAR   XREG(0xE609)
#define REVCTL         XREG(0xE60B)

/* Endpoint configuration */
#define EP2CFG         XREG(0xE612)
#define EP4CFG         XREG(0xE613)
#define EP6CFG         XREG(0xE614)
#define EP8CFG         XREG(0xE615)
#define EP2FIFOCFG     XREG(0xE618)
#define EP6FIFOCFG     XREG(0xE61A)
#define EP6AUTOINLENH  XREG(0xE624)
#define EP6AUTOINLENL  XREG(0xE625)

/* Interrupts */
#define USBIE          XREG(0xE65C)
#define USBIRQ         XREG(0xE65D)
#define EPIE           XREG(0xE65E)
#define EPIRQ          XREG(0xE65F)
#define INTSETUP       XREG(0xE668)

/* Port configuration and I2C */
#define PORTACFG       XREG(0xE670)
#define PORTCCFG       XREG(0xE671)
#define PORTECFG       XREG(0xE672)
#define I2CS           XREG(0xE678)
#define I2DAT          XREG(0xE679)
#define I2CTL          XREG(0xE67A)

/* USB control */
#define USBCS          XREG(0xE680)
#define SUSPEND        XREG(0xE681)
#define WAKEUPCS       XREG(0xE682)
#define TOGCTL         XREG(0xE683)
#define EP0BCH         XREG(0xE68A)
#define EP0BCL         XREG(0xE68B)
#define EP0CS          XREG(0xE6A0)
#define EP2CS          XREG(0xE6A3)
#define EP6CS          XREG(0xE6A5)
#define SUDPTRH        XREG(0xE6B3)
#define SUDPTRL        XREG(0xE6B4)
#define SUDPTRCTL      XREG(0xE6B5)
#define SETUPDAT       ((volatile __xdata BYTE *)0xE6B8)
#define EP0BUF         ((volatile __xdata BYTE *)0xE740)

/* Special function registers */
__sfr __at(0x80) IOA;
__sfr __at(0x87) PCON;
__sfr __at(0x8E) CKCON;
__sfr __at(0x91) EXIF;
__sfr __at(0xA0) IOC;
__sfr __at(0xA8) IE;
__sfr __at(0xB1) IOE;
__sfr __at(0xB2) OEA;
__sfr __at(0xB4) OEC;
__sfr __at(0xB6) OEE;
__sfr __at(0xC8) T2CON;
__sfr __at(0xCA) RCAP2L;
__sfr __at(0xCB) RCAP2H;
__sfr __at(0xCC) TL2;
__sfr __at(0xCD) TH2;
__sfr __at(0xD8) EICON;
__sfr __at(0xE8) EIE;

__sbit __at(0x80) PA0;
__sbit __at(0xA0) PC0;
__sbit __at(0xA1) PC1;
__sbit __at(0xA2) PC2;
__sbit __at(0xA5) PC5;
__sbit __at(0xA6) PC6;
__sbit __at(0xA7) PC7;
__sbit __at(0xAF) EA;
__sbit __at(0xAD) ET2;
__sbit __at(0xCA) TR2;
__sbit __at(0xCF) TF2;
__sbit __at(0xDC) RESI;
__sbit __at(0xDD) ERESI;
__sbit __at(0xE8) EUSB;

/* Bits */
#define bmHSM      0x80   /* USBCS */
#define bmDISCON   0x08
#define bmRENUM    0x02
#define bmHSNAK    0x80   /* EP0CS */
#define bmEPBUSY   0x02
#define bmEPSTALL  0x01
#define bmHSGRANT  0x20   /* USBIRQ / USBIE */
#define bmURES     0x10
#define bmSUSP     0x08
#define bmSUTOK    0x04
#define bmSUDAV    0x01
#define bmSTART    0x80   /* I2CS */
#define bmSTOP     0x40
#define bmLASTRD   0x20
#define bmID1      0x10
#define bmBERR     0x04
#define bmACK      0x02
#define bmDONE     0x01
#define bm400KHZ   0x01   /* I2CTL */
#define bmUSBINT   0x10   /* EXIF */
#define bmWU2      0x80   /* WAKEUPCS */
#define bmWU       0x40

#define SYNCDELAY __asm nop; nop; nop; nop; __endasm

#endif
