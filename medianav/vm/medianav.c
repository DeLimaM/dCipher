/*
 * MediaNav machine: the parts of an Alchemy Au1300 board that the unit's Windows CE 6 kernel touches.
 *
 * The kernel image (NK.BIN unfolded to a flat file, built for 0x80100000) is loaded at physical 0x00100000 and
 * started by a stub at the reset vector. Every access to the SoC range that no device model claims goes to a
 * catch-all region that reads as zero and logs the address, size, value and guest PC (-d unimp), so that the
 * kernel itself shows which peripheral it needs next.
 *
 * CPU: 24Kf with the Au1300 PRId and 32 TLB entries. Memory: RAM, and the memory pools above it. Devices: UARTs
 * (interrupts, receive FIFO), system block (clock registers, 32 kHz RTC and TOY counters with their match
 * registers), GPINT interrupt controller, LCD controller shown as a graphic console, SD0 controller with the eMMC
 * card (raw image given with -drive if=none,id=emmc) and the DDMA controller that feeds it, PSC3 as SMBus master
 * with the touch panel controller on it (absolute pointer input: the left button is the pen), PSC0 and PSC2 as I2S
 * (audio dropped), the USB setup block with EHCI and OHCI controllers (QEMU's) for a USB key; with micom=on, a MICOM
 * on UART1 that answers MicomManager.exe from a table of items (micom-table); with mali=on, the registers of the
 * Mali-200 GPU (PP, GP and MMU; vertex shader run, PP clear written; job snapshots with mali-dump) and its graphics
 * memory. Register layouts: Alchemy Au13xx BSP for Windows CE (au1x00.h, au1x00.s, OAL sources and drivers) and
 * Linux arch/mips/alchemy.
 *
 * This file is meant to be built inside the QEMU source tree (hw/mips/medianav.c), hence its licence.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "hw/boards.h"
#include "hw/clock.h"
#include "hw/irq.h"
#include "hw/loader.h"
#include "hw/mips/mips.h"
#include "hw/sysbus.h"
#include "monitor/qdev.h"
#include "chardev/char-fe.h"
#include "exec/address-spaces.h"
#include "exec/cpu-common.h"
#include "sysemu/block-backend.h"
#include "sysemu/reset.h"
#include "sysemu/sysemu.h"
#include "ui/console.h"
#include "ui/input.h"
#include "cpu.h"
#include "target/mips/internal.h"
#include "mali_gp.h"
#include "mali_plbu.h"
#include "mali_pp.h"

/* ROMHDR of the 5.2.8 kernel: RAM from 0x81066000 to 0x90000000, so 256 MiB of physical RAM from 0. */
#define RAM_SIZE (256 * MiB)
#define KERNEL_PHYS 0x00100000
#define KERNEL_ENTRY 0x80100004
/* CPU frequency is 12 MHz times cpupll; 32 is the BSP's normal setting (384 MHz). */
#define CPUPLL_DEFAULT 32
#define CPU_HZ (12000000 * CPUPLL_DEFAULT)

/*
 * CPU: QEMU's 24Kf with the Alchemy core's identity and TLB size. The OAL of the unit writes 32 TLB entries from a
 * table (loop bound 32 at 0x80109388 in the 5.2.8 kernel); 24Kf has 16. PRId 0x800C8000 is "Au13xx AA", revision 0.
 */
#define AU1300_PRID 0x800c8000
#define AU1300_TLB_ENTRIES 32

#define BOOT_PHYS 0x1fc00000
#define BOOT_SIZE (4 * KiB)

/* Everything from the end of RAM to the top of the 512 MiB window: SoC registers and static bus (boot ROM above). */
#define SOC_BASE 0x10000000
#define SOC_SIZE 0x10000000

#define UART_BASE 0x10100000
#define UART_STRIDE 0x1000
#define UART_COUNT 4
#define UART_RXDATA 0x00
#define UART_TXDATA 0x04
#define UART_INTEN 0x08
#define UART_INTCAUSE 0x0c
#define UART_FIFOCTRL 0x10
#define UART_LINESTAT 0x1c
#define UART_MDMSTAT 0x20
#define UART_LINESTAT_TE (1 << 6)
#define UART_LINESTAT_TT (1 << 5)
#define UART_LINESTAT_DR (1 << 0)
#define UART_INTEN_TIE (1 << 1)
#define UART_INTEN_RIE (1 << 0)
#define UART_INTCAUSE_IP (1 << 0)
#define UART_INTCAUSE_IID_TBA (1 << 1)
#define UART_INTCAUSE_IID_RDA (2 << 1)
#define UART_INTCAUSE_IID_CTO (6 << 1)
#define UART_FIFOCTRL_RR (1 << 1)
#define UART_MDMSTAT_LINES 0xb0 /* DCD, DSR and CTS asserted */
#define UART_FIFO 16
#define CHANNEL_UART0 88
#define CHANNEL_UART1 17
#define CHANNEL_UART2 25
#define CHANNEL_UART3 27
#define UART_REGS (0x110 / 4)

/* MICOM link (MicomManager.exe, CProtocol): UART1, frames 0xAA, (manager << 4) | group, command, length, payload,
 * XOR of the previous bytes; 0xA6 alone acknowledges. */
#define MICOM_UART 1
#define MICOM_SYNC 0xaa
#define MICOM_ACK 0xa6
#define MICOM_GROUP_COMMAND 1
#define MICOM_GROUP_NOTIFY 2
#define MICOM_GROUP_READ 5
#define MICOM_GROUP_WRITE 6
#define MICOM_GROUP_READ_DATA 0xd
#define MICOM_FRAME_MAX (4 + 255 + 1)
/* SetReadData keeps at most 0x88 payload bytes of a read answer. */
#define MICOM_READ_MAX 0x88
#define MICOM_ITEMS 256
#define MICOM_OUT 2048
/* Time from the end of a frame to the start of the answer. */
#define MICOM_DELAY_NS (500 * SCALE_US)

#define GPINT_BASE 0x10200000
#define GPINT_SIZE 0x2000
#define GPINT_BANKS 4
#define GPINT_CHANNELS (32 * GPINT_BANKS)
#define GPINT_PIN_VAL 0x00
#define GPINT_PIN_VALCLR 0x10
#define GPINT_INT_PEND 0x20
#define GPINT_PRI_ENC 0x30
#define GPINT_INT_MASK 0x40
#define GPINT_INT_MASKCLR 0x50
#define GPINT_DMA_SEL 0x60
#define GPINT_DEV_SEL 0x80
#define GPINT_DEV_SELCLR 0x90
#define GPINT_RESET_VAL 0xa0
#define GPINT_CFG 0x1000
#define GPINT_NONE 127
#define GPINT_CFG_LINE(cfg) (((cfg) >> 2) & 3)
#define GPINT_CFG_MODE(cfg) (((cfg) >> 4) & 7)
#define GPINT_MODE_LOW 1
#define GPINT_MODE_HIGH 2
#define GPINT_MODE_FALL 5
#define GPINT_MODE_RISE 6
#define GPINT_MODE_CHANGE 7
/* GPINT request line n is CPU interrupt n + 2 (Cause.IP2 to IP5). */
#define GPINT_CPU_IRQ_BASE 2

/* Interrupt channels of the system block (au1x00.s, CPU_AU13XX). */
#define CHANNEL_TOYTICK 80
#define CHANNEL_TOYMATCH0 81
#define CHANNEL_RTCTICK 84
#define CHANNEL_RTCMATCH0 85

#define SYS_BASE 0x10900000
#define SYS_SIZE 0x1000
#define SYS_TOYTRIM 0x00
#define SYS_TOYWRITE 0x04
#define SYS_TOYMATCH0 0x08
#define SYS_TOYMATCH2 0x10
#define SYS_CNTRCTRL 0x14
#define SYS_TOYREAD 0x40
#define SYS_RTCTRIM 0x44
#define SYS_RTCWRITE 0x48
#define SYS_RTCMATCH0 0x4c
#define SYS_RTCMATCH2 0x54
#define SYS_RTCREAD 0x58
#define SYS_CPUPLL 0x60
#define SYS_REGS (0x114 / 4)
/* Control bits kept as written; the write-pending status bits always read 0 (writes complete at once). */
#define CNTRCTRL_BP (1 << 14)
#define CNTRCTRL_REN (1 << 13)
#define CNTRCTRL_BRT (1 << 12)
#define CNTRCTRL_TEN (1 << 11)
#define CNTRCTRL_BTT (1 << 10)
#define CNTRCTRL_EO (1 << 8)
#define CNTRCTRL_32S (1 << 5)
#define CNTRCTRL_WRITABLE (CNTRCTRL_BP | CNTRCTRL_REN | CNTRCTRL_BRT | CNTRCTRL_TEN | CNTRCTRL_BTT | CNTRCTRL_EO)
#define OSC_HZ 32768

/*
 * Memory pools that the kernel's MEMPOOL driver reserves above RAM (MAE, LCD, ITE, EXT regions, printed at boot):
 * physical 0x30000000 to 0x37FFFFFF.
 */
#define POOL_BASE 0x30000000
#define POOL_SIZE (128 * MiB)

/* LCD controller, Au1200 layout (AU1200_LCD in au1x00.h): four windows composed over a background colour. */
#define LCD_BASE 0x15000000
#define LCD_SIZE 0x1000
#define LCD_SCREEN 0x04
#define LCD_BACKCOLOR 0x08
#define LCD_WINENABLE 0x24
#define LCD_COLORKEY 0x28
#define LCD_COLORKEYMSK 0x2c
#define LCD_INTSTATUS 0x48
#define LCD_INTENABLE 0x4c
#define LCD_WINDOW0 0x100
#define LCD_WINDOW_STRIDE 0x20
#define LCD_WINCTRL0 0x00
#define LCD_WINCTRL1 0x04
#define LCD_WINCTRL2 0x08
#define LCD_WINBUF0 0x0c
#define LCD_WINBUF1 0x10
#define LCD_WINBUFCTRL 0x14
#define LCD_WINDOWS 4
#define LCD_SCREEN_SEN (1u << 31)
#define LCD_INT_SD (1u << 2) /* screen disabled */
#define LCD_INT_SA (1u << 1) /* start of active video, end of the vertical blank */
#define LCD_INT_SS (1u << 0) /* start of sync, start of the vertical blank */
#define LCD_WINCTRL2_CKMODE(ctrl2) (((ctrl2) >> 24) & 3)
#define LCD_CKMODE_OFF 0
#define LCD_CKMODE_THIS_WINDOW 3 /* the window shows where the pixel of the other pipe has the key colour */
#define LCD_WINBUFCTRL_DB (1u << 1)
#define LCD_WINBUFCTRL_DBN (1u << 0)
#define LCD_FRM_RGB565 6
#define LCD_FRM_24BPP 12
#define LCD_FRM_32BPP 13
#define LCD_FRAME_NS (NANOSECONDS_PER_SECOND / 60)
/* Vertical blank within each frame; chosen, the panel timing registers are not read. */
#define LCD_VBLANK_NS (1000 * 1000)
#define CHANNEL_LCD 91

/* SD0 controller (Au1100 SD layout, au1x00.h), the unit's eMMC slot. */
#define SD0_BASE 0x10600000
#define SD_SIZE 0x1000
#define SD_TXPORT 0x00
#define SD_RXPORT 0x04
#define SD_CONFIG 0x08
#define SD_ENABLE 0x0c
#define SD_CONFIG2 0x10
#define SD_BLKSIZE 0x14
#define SD_STATUS 0x18
#define SD_DEBUG 0x1c
#define SD_CMD 0x20
#define SD_CMDARG 0x24
#define SD_RESP3 0x28
#define SD_RESP0 0x34
#define SD_TIMEOUT 0x38
#define SD_ENABLE_R (1u << 1)
#define SD_CONFIG_I (1u << 15)
/* Status bits that can raise the interrupt, each enabled by the config bit at the same position. */
#define SD_INT_SOURCES 0xffff7c00u
#define SD_ST_RF (1u << 29)
#define SD_ST_RA (1u << 28)
#define SD_ST_RH (1u << 27)
#define SD_ST_TA (1u << 26)
#define SD_ST_TE (1u << 25)
#define SD_ST_TH (1u << 24)
#define SD_ST_DT (1u << 19)
#define SD_ST_DD (1u << 18)
#define SD_ST_RAT (1u << 17)
#define SD_ST_CR (1u << 16)
#define SD_ST_NE (1u << 10)
#define SD_ST_DB (1u << 5)
#define SD_ST_CB (1u << 4)
#define SD_ST_DCRCW_NONE 2u
#define SD_CONFIG2_DP (1u << 10)
#define SD_CMD_GO (1u << 0)
#define SD_CMD_RY (1u << 1)
#define SD_CMD_CT(cmd) (((cmd) >> 4) & 0xf)
#define SD_CMD_CI(cmd) (((cmd) >> 8) & 0xff)
#define SD_CT_SBW 1
#define SD_CT_SBR 2
#define SD_CT_MBW 3
#define SD_CT_MBR 4
#define SD_MAX_BLOCK 1024
/* Time from writing the command register to the response, in guest (virtual) time. */
#define SD_CMD_NS 20000
/*
 * Time a DDMA descriptor takes per byte (20 MB/s, the order of an eMMC's transfer rate). Moving a whole descriptor
 * chain at once breaks the unit's double-buffered SD driver: its IST expects one descriptor to finish at a time, and
 * when it finds both done it refills the wrong one while the engine waits on the other.
 */
#define DDMA_NS_PER_BYTE 50
#define CHANNEL_SD0 89

/* eMMC card states (JEDEC), as reported in bits 12:9 of the R1 card status. */
#define EMMC_IDLE 0
#define EMMC_READY 1
#define EMMC_IDENT 2
#define EMMC_STBY 3
#define EMMC_TRAN 4
#define EMMC_DATA 5
#define EMMC_RCV 6
#define EMMC_PRG 7
#define EMMC_R1_READY_FOR_DATA (1u << 8)
#define EMMC_R1_OUT_OF_RANGE (1u << 31)
#define EMMC_R1_ILLEGAL_COMMAND (1u << 22)
/* OCR: ready (power-up done), sector addressing, 2.7-3.6 V and 1.70-1.95 V. */
#define EMMC_OCR 0xc0ff8080u
#define EXT_CSD_BUS_WIDTH 183
#define EXT_CSD_HS_TIMING 185
#define EXT_CSD_REV 192
#define EXT_CSD_STRUCTURE 194
#define EXT_CSD_CARD_TYPE 196
#define EXT_CSD_SEC_COUNT 212
#define EXT_CSD_S_CMD_SET 504

/* Descriptor-based DMA controller (DDMA, AU1X00_DDMA in au1x00.h): 16 channels, then the global registers. */
#define DDMA_BASE 0x14002000
#define DDMA_SIZE 0x1010
#define DDMA_CHANNELS 16
#define DDMA_CH_STRIDE 0x100
#define DDMA_CH_CFG 0x00
#define DDMA_CH_DES_PTR 0x04
#define DDMA_CH_STAT_PTR 0x08
#define DDMA_CH_DBELL 0x0c
#define DDMA_CH_IRQ 0x10
#define DDMA_CH_STAT 0x14
#define DDMA_CH_BYTECNT 0x18
#define DDMA_CONFIG 0x1000
#define DDMA_INTSTAT 0x1004
#define DDMA_THROTTLE 0x1008
#define DDMA_INTEN 0x100c
#define DDMA_CHANCFG_EN (1u << 0)
#define DDMA_CHANSTATUS_H (1u << 0)
#define DDMA_DESC_V (1u << 31)
#define DDMA_DESC_IE (1u << 8)
#define DDMA_DESC_SID(cmd0) (((cmd0) >> 25) & 0x1f)
#define DDMA_DESC_DID(cmd0) (((cmd0) >> 20) & 0x1f)
#define DDMA_DESC_BC(cmd1) ((cmd1) & 0x1ffff)
#define DDMA_DESC_NXT(ptr) (((ptr) & 0x7ffffff) << 5)
/* Device IDs of the Au13xx DDMA (DDMA_*_ID in au1x00.h). */
#define DDMA_ID_SD0_TX 8
#define DDMA_ID_SD0_RX 9
#define DDMA_ID_PSC0_TX 14
#define DDMA_ID_PSC0_RX 15
#define DDMA_ID_PSC2_TX 18
#define DDMA_ID_PSC2_RX 19
#define DDMA_ID_ALWAYS_HIGH 31
#define CHANNEL_DDMA 75
/*
 * Time an I2S descriptor takes per byte: 44.1 kHz, 16-bit stereo, the rate the BSP's I2S driver sets on its codec
 * (WM8731_SC in I2S.cpp).
 */
#define I2S_NS_PER_BYTE (NANOSECONDS_PER_SECOND / (44100 * 4))

/*
 * PSC3 as SMBus master (PSC_SMB in au1x00.h), as the unit's psc_smbus.dll drives it: transmit words queued in
 * TXRX, started by PCR.MS, completion seen in EVNT.MD, received bytes read back from TXRX. PSC0 and PSC2 are I2S
 * (below); PSC1 (SPI) stays unmodelled.
 */
#define PSC3_BASE 0x10a03000
#define PSC_SIZE 0x1000
#define PSC_SEL 0x00
#define PSC_CTL 0x04
#define SMB_CFG 0x08
#define SMB_MSK 0x0c
#define SMB_PCR 0x10
#define SMB_STS 0x14
#define SMB_EVNT 0x18
#define SMB_TXRX 0x1c
#define SMB_TMR 0x20
#define PSC_CTL_ENABLE 0x3 /* CE | EN */
#define SMB_CFG_DE (1u << 26)
#define SMB_PCR_MS (1u << 0)
#define SMB_PCR_DC (1u << 2)
#define SMB_PCR_RC (1u << 6)
#define SMB_STS_SR (1u << 0)
#define SMB_STS_DR (1u << 1)
#define SMB_STS_TE (1u << 9)
#define SMB_STS_RE (1u << 12)
#define SMB_EVNT_MD (1u << 4)
#define SMB_EVNT_AN (1u << 29)
/* End of a segment: stop, or restart (bit 28 where the unit's driver puts it, bit 30 in the BSP's au1x00.h). */
#define SMB_TXRX_RSR_UNIT (1u << 28)
#define SMB_TXRX_STP (1u << 29)
#define SMB_TXRX_RSR_BSP (1u << 30)
#define SMB_TXRX_END (SMB_TXRX_RSR_UNIT | SMB_TXRX_STP | SMB_TXRX_RSR_BSP)
#define SMB_FIFO 16

/*
 * PSC0 and PSC2 as I2S (PSC_I2S in au1x00.h), the PSCs of wavedev2_i2s2.dll and wavedev2_i2s.dll. Their init waits
 * for SR once the PSC is enabled, then for DR once the I2S unit is (CFG.DE); without both, no wave device is
 * registered, waveOutGetNumDevs() returns 0 and the USB host stack's audio class makes j_stack_init fail. The FIFOs
 * read empty: audio goes through the DDMA, which drops what it sends and receives silence.
 */
#define PSC0_BASE 0x10a00000
#define PSC2_BASE 0x10a02000
#define I2S_CFG 0x08
#define I2S_MSK 0x0c
#define I2S_PCR 0x10
#define I2S_STS 0x14
#define I2S_EVNT 0x18
#define I2S_TXRX 0x1c
#define I2S_UDF 0x20
#define I2S_CFG_DE (1u << 26)
#define I2S_STS_SR (1u << 0)
#define I2S_STS_DR (1u << 1)
#define I2S_STS_TE (1u << 9)
#define I2S_STS_RE (1u << 12)

/*
 * USB block (AU13XX_USB in au1x00.h). The setup registers keep what is written; INTR_STATUS shows the interrupt
 * lines of the controllers (USB_INTR_*), and GPINT 90 (the IRQ of the USB controllers in the registry) is high
 * while a status bit that INTR_ENABLE lets through is set. USBware.dll, the host stack, starts only when it finds
 * both its controllers: EHCI at 0x14020000 (QEMU's platform EHCI, its window cut short of the first OHCI
 * controller at 0x14020400, not modelled) and OHCI at 0x14020800 (QEMU's, with its own bus). The buses are
 * "ehci.0" and "ohci.0"; a usb-storage device on either is the key.
 */
#define USB_EHCI_BASE 0x14020000
#define USB_EHCI_SIZE 0x400
#define USB_OHCI1_BASE 0x14020800
#define USB_CTL_BASE 0x14021000
#define USB_CTL_SIZE 0x100
#define USB_INTR_STATUS 0xc4
#define USB_INTR_ENABLE 0xc8
#define USB_INTR_OHCI1_BIT 1
#define USB_INTR_EHCI_BIT 2
#define CHANNEL_USB 90

/*
 * Touch panel controller on the SMBus, as TouchI2C.dll uses it. A two-byte write sets a register, a one-byte
 * write selects what the next read returns; a read gives 12 bits, left-aligned in two bytes, the two low bits of
 * the second byte clear (set, the driver retries). The driver turns the value read after selecting 0xa9 into its
 * uncalibrated X (0xfff - value) and the one after 0xa5 into its uncalibrated Y. GPINT 67 (falling edge, its
 * interrupt) and 35 both read high while the pen is up; the driver samples while either is low, every 2 ms on an
 * RTC match timer.
 */
#define TOUCH_I2C_ADDR 0x48
#define TOUCH_SELECT_Y 0x52 /* select byte 0xa5 shifted right */
#define TOUCH_SELECT_X 0x54 /* select byte 0xa9 shifted right */
#define TOUCH_RAW_MAX 0xffe
#define TOUCH_PEN_IRQ 67
#define TOUCH_PEN_LEVEL 35
#define TOUCH_WIDTH 800
#define TOUCH_HEIGHT 480
/* A press lasts at least this long in guest time, so that a click between two monitor commands is seen. */
#define TOUCH_HOLD_NS (100 * SCALE_MS)
/*
 * Uncalibrated coordinates of a screen point: least-squares fit (thousandths) to the calibration TouchI2C.dll
 * writes to HKLM\HARDWARE\DEVICEMAP\TOUCH\CalibrationData at each start, "2043,2034 3185,3074 3185,1003 891,993
 * 900,3095", for the points its TouchPanelGetDeviceCaps gives: centre, then (20 %, 20 %), (20 %, 80 %),
 * (80 %, 80 %), (80 %, 20 %) of 800 x 480.
 */
#define TOUCH_CAL_X0 2041
#define TOUCH_CAL_XX (-4770)
#define TOUCH_CAL_XY (-16)
#define TOUCH_CAL_Y0 2040
#define TOUCH_CAL_YX 11
#define TOUCH_CAL_YY (-7245)

/*
 * Mali-200 GPU (machine option mali=on), as HKLM\Drivers\BuiltIn\MALI\Resources gives it to MaliDrv.dll: PP
 * (fragment processor) at 0x10500000 with IRQ 78, GP (MaliGP2: vertex shader and polygon list builder) at 0x10502000
 * with IRQ 77, MMU at 0x10503000 with IRQ 76, and the graphics memory at 0x38000000. Register offsets and bits: ARM's
 * Utgard kernel driver (regs/mali_200_regs.h, regs/mali_gp_regs.h, common/mali_mmu.h); reset sequences and the
 * registers they use as witnesses: the unit's MaliDrv.dll (r2p0).
 */
#define MALI_PP_BASE 0x10500000
#define MALI_PP_SIZE 0x2000
#define MALI_GP_BASE 0x10502000
#define MALI_MMU_BASE 0x10503000
#define MALI_CORE_SIZE 0x1000
#define MALI_MEM_BASE 0x38000000
#define MALI_MEM_SIZE (128 * MiB)
#define CHANNEL_MALI_MMU 76
#define CHANNEL_MALI_GP 77
#define CHANNEL_MALI_PP 78
/* Product ids that MaliDrv.dll requires (top half), revision r0p4 as its hardware variant line prints. */
#define MALI_GP_VERSION 0x0a070004
#define MALI_PP_VERSION 0xc8070004

#define GP_BANK_SIZE 0x98
#define GP_CMD 0x20
#define GP_INT_RAWSTAT 0x24
#define GP_INT_CLEAR 0x28
#define GP_INT_MASK 0x2c
#define GP_INT_STAT 0x30
#define GP_STATUS 0x68
#define GP_VERSION 0x6c
#define GP_CMD_START_VS (1u << 0)
#define GP_CMD_START_PLBU (1u << 1)
#define GP_CMD_RESET (1u << 5)
#define GP_CMD_STOP_BUS (1u << 9)
#define GP_STATUS_VS_ACTIVE (1u << 1)
#define GP_STATUS_BUS_STOPPED (1u << 2)
#define GP_STATUS_PLBU_ACTIVE (1u << 3)
#define GP_IRQ_VS_END_CMD_LST (1u << 0)
#define GP_IRQ_PLBU_END_CMD_LST (1u << 1)
#define GP_VSCL_START 0x00
#define GP_VSCL_END 0x04
#define GP_PLBUCL_START 0x08
#define GP_PLBUCL_END 0x0c

#define PP_BANK_SIZE 0x10f0
#define PP_VERSION 0x1000
#define PP_STATUS 0x1008
#define PP_CTRL_MGMT 0x100c
#define PP_INT_RAWSTAT 0x1020
#define PP_INT_CLEAR 0x1024
#define PP_INT_MASK 0x1028
#define PP_INT_STATUS 0x102c
#define PP_CTRL_STOP_BUS (1u << 0)
#define PP_CTRL_FORCE_RESET (1u << 5)
#define PP_CTRL_START_RENDERING (1u << 6)
#define PP_STATUS_RENDERING_ACTIVE (1u << 0)
#define PP_STATUS_BUS_STOPPED (1u << 4)
#define PP_IRQ_END_OF_FRAME (1u << 0)
#define PP_FRAME 0x0000
#define PP_RSW 0x0004

#define MMU_DTE_ADDR 0x00
#define MMU_STATUS 0x04
#define MMU_COMMAND 0x08
#define MMU_PAGE_FAULT_ADDR 0x0c
#define MMU_ZAP_ONE_LINE 0x10
#define MMU_INT_RAWSTAT 0x14
#define MMU_INT_CLEAR 0x18
#define MMU_INT_MASK 0x1c
#define MMU_INT_STATUS 0x20
#define MMU_CMD_ENABLE_PAGING 0
#define MMU_CMD_DISABLE_PAGING 1
#define MMU_CMD_ENABLE_STALL 2
#define MMU_CMD_DISABLE_STALL 3
#define MMU_CMD_ZAP_CACHE 4
#define MMU_CMD_PAGE_FAULT_DONE 5
#define MMU_CMD_HARD_RESET 6
#define MMU_STATUS_PAGING (1u << 0)
#define MMU_STATUS_PAGE_FAULT (1u << 1)
#define MMU_STATUS_STALL (1u << 2)
#define MMU_STATUS_IDLE (1u << 3)
#define MMU_STATUS_REPLAY_EMPTY (1u << 4)
/* Page directory and page table entries: physical address of the next level or page, and flags. */
#define MMU_ENTRY_PRESENT (1u << 0)
#define MMU_ENTRY_ADDR_MASK 0xfffff000u
#define MMU_TABLE_ENTRIES 1024
#define MMU_PAGE_SIZE 4096

/*
 * Job snapshot (mali-dump=DIR), one file per job start, all words little-endian: header (magic "MALIJOB1", core
 * 0 for GP and 1 for PP, the value written to the command register, MMU DTE, number of register words, number of
 * pages), the core's register bank, then each page the MMU maps present: Mali virtual address, page table entry,
 * 4096 bytes of content.
 */
/*
 * Guest time a job takes before its end-of-job interrupt; chosen, not measured. MaliDrv.dll's hang check runs at an
 * interval it clamps to 100 ms at least, and takes a GP job whose command list addresses have not moved by then for
 * hung, so a job ends well within it.
 */
#define MALI_GP_JOB_NS (1 * 1000 * 1000)
#define MALI_PP_JOB_NS (4 * 1000 * 1000)

#define MALI_DUMP_MAGIC "MALIJOB1"
#define MALI_DUMP_MAX 64
#define MALI_DUMP_GP 0
#define MALI_DUMP_PP 1

/* An address and PC pair is logged this many times; polling loops would flood the log otherwise. */
#define UNIMP_LOG_REPEAT 3

typedef struct {
    MemoryRegion mmio;
    qemu_irq cpu_irq[4];
    uint32_t pin_val[GPINT_BANKS];
    uint32_t pend[GPINT_BANKS];
    uint32_t mask[GPINT_BANKS];
    uint32_t dev_sel[GPINT_BANKS];
    uint32_t dma_sel;
    uint32_t cfg[GPINT_CHANNELS];
    bool input[GPINT_CHANNELS];
} AuGpint;

typedef struct {
    MemoryRegion mmio;
    CharBackend chr;
    AuGpint *gpint;
    int channel;
    uint32_t regs[UART_REGS];
    uint8_t rx[UART_FIFO];
    unsigned rx_head;
    unsigned rx_count;
    bool thre; /* transmitter-empty interrupt pending */
    struct Micom *micom; /* the MICOM responder on this UART, or NULL */
} AuUart;

/* One item of the MICOM's memory, as MicomManager reads and writes it: manager, item number, bytes. */
typedef struct {
    uint8_t manager;
    uint32_t number;
    uint8_t length;
    uint8_t data[255];
} MicomItem;

typedef struct Micom {
    bool enabled;
    char *table;
    AuUart *uart;
    QEMUTimer *timer;
    uint8_t frame[MICOM_FRAME_MAX]; /* frame being received from the guest */
    unsigned frame_length;
    uint8_t answer[MICOM_OUT]; /* answers waiting for the timer */
    unsigned answer_length;
    uint8_t out[MICOM_OUT]; /* bytes on their way to the guest's receive FIFO */
    unsigned out_head;
    unsigned out_count;
    MicomItem items[MICOM_ITEMS];
    unsigned item_count;
    uint16_t boot_flags;
} Micom;

/* One 32 kHz counter: value = base + ticks elapsed since ref_ns at the current rate. */
typedef struct {
    uint32_t base;
    int64_t ref_ns;
    uint32_t match[3];
    uint32_t last; /* value at the last tick check */
} AuCounter;

typedef struct {
    MemoryRegion mmio;
    QEMUTimer *timer;
    AuGpint *gpint;
    uint32_t regs[SYS_REGS];
    uint32_t cntrctrl;
    AuCounter toy;
    AuCounter rtc;
} AuSys;

typedef struct {
    MemoryRegion mmio;
    QEMUTimer *frame;
    QemuConsole *con;
    AuGpint *gpint;
    uint32_t regs[LCD_SIZE / 4];
    uint32_t status; /* latched interrupt status, write one to clear */
    bool vblank; /* between SS and SA of the current frame */
    bool cursor_defined;
} AuLcd;

/* eMMC card on SD0, backed by the drive whose id is "emmc" (-drive if=none,id=emmc,...). */
typedef struct {
    BlockBackend *blk;
    uint64_t sectors;
    int state;
    uint16_t rca;
    uint8_t cid[16];
    uint8_t csd[16];
    uint8_t ext_csd[512];
    uint32_t erase_start;
    uint32_t erase_end;
} Emmc;

typedef struct AuDdma AuDdma;

enum { SD_DATA_NONE, SD_DATA_READ, SD_DATA_WRITE };
enum { SD_SRC_IMAGE, SD_SRC_EXT_CSD };

typedef struct {
    MemoryRegion mmio;
    QEMUTimer *cmd_timer;
    AuGpint *gpint;
    AuDdma *ddma;
    Emmc card;
    uint32_t config;
    uint32_t enable;
    uint32_t config2;
    uint32_t blksize;
    uint32_t status; /* latched bits, write one to clear */
    uint32_t debug;
    uint32_t cmd;
    uint32_t cmdarg;
    uint32_t resp[4]; /* resp[0] is SD_RESP0 */
    uint32_t timeout;
    /* Data phase: blocks still to move after the one in buf, and where the next one comes from or goes to. */
    int dir;
    int source;
    uint32_t block_size;
    uint64_t blocks_left;
    uint64_t next_sector;
    uint8_t buf[SD_MAX_BLOCK];
    uint32_t buf_pos;
    uint32_t buf_len;
} AuSd;

typedef struct {
    uint32_t cfg;
    uint32_t des_ptr;
    uint32_t stat_ptr;
    uint32_t irq;
    uint32_t bytecnt;
    uint32_t done; /* bytes already moved for the current descriptor */
    int64_t due;   /* virtual time when the current descriptor may move, 0 before it is started */
} DdmaChannel;

struct AuDdma {
    MemoryRegion mmio;
    AuGpint *gpint;
    AuSd *sd;
    QEMUTimer *pace; /* fires at the earliest due time of the channels */
    DdmaChannel ch[DDMA_CHANNELS];
    uint32_t config;
    uint32_t throttle;
    uint32_t inten;
    uint32_t unsupported_logged; /* channels whose device IDs were already reported */
};

/* Touch panel controller and the pen, as the input handler and the guest see them. */
typedef struct {
    AuGpint *gpint;
    QEMUTimer *release;
    QemuInputHandlerState *input;
    int x, y;     /* pen position, pixels of the 800 x 480 panel */
    bool button;  /* left button held, as the last input events left it */
    bool down;    /* pen on the panel, as the controller reports it */
    int64_t down_since;
    uint8_t select;     /* byte of the last one-byte write: what reads return */
    unsigned read_pos;  /* bytes already read since that write */
    uint8_t regs[256];  /* registers set by two-byte writes, kept for inspection only */
} Touch;

typedef struct {
    MemoryRegion mmio;
    Touch *touch;
    uint32_t sel;
    uint32_t ctl;
    uint32_t cfg;
    uint32_t msk;
    uint32_t evnt; /* latched events, write one to clear */
    uint32_t tmr;
    uint32_t tx[SMB_FIFO];
    unsigned tx_count;
    uint8_t rx[SMB_FIFO];
    unsigned rx_head;
    unsigned rx_count;
} AuSmb;

typedef struct {
    MemoryRegion mmio;
    hwaddr base;
    uint32_t sel;
    uint32_t ctl;
    uint32_t cfg;
    uint32_t msk;
    uint32_t udf;
} AuI2s;

typedef struct {
    MemoryRegion mmio;
    MemoryRegion ehci_window;
    AuGpint *gpint;
    uint32_t regs[USB_CTL_SIZE / 4];
    uint32_t lines; /* interrupt lines of the controllers, as INTR_STATUS bits */
} AuUsb;

/* One Mali core's interrupt registers; the line is RAWSTAT & MASK, level high. */
typedef struct {
    uint32_t rawstat;
    uint32_t mask;
    int channel;
} MaliIrq;

typedef struct {
    bool enabled;
    AuGpint *gpint;
    MemoryRegion pp_mmio, gp_mmio, mmu_mmio, mem;
    uint32_t pp[PP_BANK_SIZE / 4];
    uint32_t pp_status;
    MaliIrq pp_irq;
    QEMUTimer *pp_job;
    uint32_t gp[GP_BANK_SIZE / 4];
    uint32_t gp_status;
    MaliIrq gp_irq;
    QEMUTimer *gp_job;
    uint32_t mmu_dte;
    uint32_t mmu_status;
    uint32_t mmu_fault_addr;
    MaliIrq mmu_irq;
    char *dump_dir;
    unsigned dump_count;
} Mali;

typedef struct {
    MIPSCPU *cpu;
    MemoryRegion boot;
    MemoryRegion pool;
    MemoryRegion soc;
    GHashTable *unimp_seen;
    AuUart uart[UART_COUNT];
    AuGpint gpint;
    AuSys sys;
    AuLcd lcd;
    AuSd sd0;
    AuDdma ddma;
    AuSmb smb;
    AuI2s i2s[2];
    AuUsb usb;
    Touch touch;
    Micom micom;
    Mali mali;
} MediaNavState;

static MediaNavState medianav;

/*
 * Guest PC of the instruction doing the current device access. cpu_restore_state() is meant for an access that
 * aborts the block: it rewinds the icount budget and overwrites PC, the branch flags and btarget with their
 * translation-time values. Here the access goes on, so all of them are put back; left changed, they derail the
 * guest.
 */
static uint32_t access_pc(void)
{
    if (!current_cpu) {
        return 0;
    }
    CPUMIPSState *env = &MIPS_CPU(current_cpu)->env;
    target_ulong pc = env->active_tc.PC, btarget = env->btarget;
    uint32_t hflags = env->hflags;
    uint16_t icount_low = current_cpu->neg.icount_decr.u16.low;
    cpu_restore_state(current_cpu, current_cpu->mem_io_pc);
    uint32_t access = (uint32_t)env->active_tc.PC;
    env->active_tc.PC = pc;
    env->btarget = btarget;
    env->hflags = hflags;
    current_cpu->neg.icount_decr.u16.low = icount_low;
    return access;
}

static void unimp_log(const char *kind, hwaddr phys, unsigned size, uint64_t value)
{
    if (!qemu_loglevel_mask(LOG_UNIMP)) {
        return;
    }
    uint32_t pc = access_pc();
    uint64_t key = ((uint64_t)pc << 32) | (uint32_t)phys | (kind[0] == 'w');
    unsigned seen = GPOINTER_TO_UINT(g_hash_table_lookup(medianav.unimp_seen, &key));
    if (seen >= UNIMP_LOG_REPEAT) {
        return;
    }
    uint64_t *stored = g_new(uint64_t, 1);
    *stored = key;
    g_hash_table_replace(medianav.unimp_seen, stored, GUINT_TO_POINTER(seen + 1));
    qemu_log("medianav: %s 0x%08" PRIx64 " size %u value 0x%08" PRIx64 " pc 0x%08x\n", kind, (uint64_t)phys,
             size, value, pc);
}

/* Catch-all for the SoC range. */

static uint64_t soc_read(void *opaque, hwaddr addr, unsigned size)
{
    unimp_log("read ", SOC_BASE + addr, size, 0);
    return 0;
}

static void soc_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    unimp_log("write", SOC_BASE + addr, size, value);
}

static const MemoryRegionOps soc_ops = {
    .read = soc_read,
    .write = soc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 1, .max_access_size = 4},
};

/*
 * UART: 16550-style, transmitter always empty (characters go out at once), 16-byte receive FIFO fed by the
 * character backend. Interrupts as the BSP serial driver uses them: receive data (RDA once the FIFO reaches its
 * trigger level, character timeout below it) and transmitter empty, which reading INTCAUSE clears and which comes
 * back after each character written or when TIE is enabled. INTCAUSE bit 0 set means nothing pending. Modem lines
 * read as asserted.
 */

static void gpint_set_input(AuGpint *g, int ch, bool level);
static void micom_from_guest(Micom *m, uint8_t byte);
static void micom_pump(Micom *m);

static const unsigned uart_rx_trigger[4] = {1, 4, 8, 14};

static uint32_t uart_intcause(AuUart *uart)
{
    uint32_t inten = uart->regs[UART_INTEN / 4];
    if ((inten & UART_INTEN_RIE) && uart->rx_count) {
        unsigned trigger = uart_rx_trigger[(uart->regs[UART_FIFOCTRL / 4] >> 6) & 3];
        return uart->rx_count >= trigger ? UART_INTCAUSE_IID_RDA : UART_INTCAUSE_IID_CTO;
    }
    if ((inten & UART_INTEN_TIE) && uart->thre) {
        return UART_INTCAUSE_IID_TBA;
    }
    return UART_INTCAUSE_IP;
}

static void uart_update_irq(AuUart *uart)
{
    if (uart->gpint) {
        gpint_set_input(uart->gpint, uart->channel, !(uart_intcause(uart) & UART_INTCAUSE_IP));
    }
}

static int uart_can_receive(void *opaque)
{
    AuUart *uart = opaque;
    return UART_FIFO - uart->rx_count;
}

static void uart_receive(void *opaque, const uint8_t *buf, int size)
{
    AuUart *uart = opaque;
    for (int i = 0; i < size && uart->rx_count < UART_FIFO; i++) {
        uart->rx[(uart->rx_head + uart->rx_count++) % UART_FIFO] = buf[i];
    }
    uart_update_irq(uart);
}

static uint64_t uart_read(void *opaque, hwaddr addr, unsigned size)
{
    AuUart *uart = opaque;
    uint32_t value;
    switch (addr) {
    case UART_RXDATA:
        if (!uart->rx_count) {
            return 0;
        }
        value = uart->rx[uart->rx_head];
        uart->rx_head = (uart->rx_head + 1) % UART_FIFO;
        uart->rx_count--;
        if (uart->micom) {
            micom_pump(uart->micom);
        }
        uart_update_irq(uart);
        qemu_chr_fe_accept_input(&uart->chr);
        return value;
    case UART_LINESTAT:
        return UART_LINESTAT_TE | UART_LINESTAT_TT | (uart->rx_count ? UART_LINESTAT_DR : 0);
    case UART_INTCAUSE:
        value = uart_intcause(uart);
        if (value == UART_INTCAUSE_IID_TBA) {
            uart->thre = false;
            uart_update_irq(uart);
        }
        return value;
    case UART_MDMSTAT:
        return UART_MDMSTAT_LINES;
    default:
        return addr / 4 < UART_REGS ? uart->regs[addr / 4] : 0;
    }
}

static void uart_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuUart *uart = opaque;
    switch (addr) {
    case UART_TXDATA: {
        uint8_t ch = value;
        qemu_chr_fe_write_all(&uart->chr, &ch, 1);
        if (uart->micom) {
            micom_from_guest(uart->micom, ch);
        }
        uart->thre = true;
        break;
    }
    case UART_INTEN:
        if ((value & UART_INTEN_TIE) && !(uart->regs[UART_INTEN / 4] & UART_INTEN_TIE)) {
            uart->thre = true;
        }
        uart->regs[UART_INTEN / 4] = value;
        break;
    case UART_FIFOCTRL:
        if (value & UART_FIFOCTRL_RR) {
            uart->rx_head = uart->rx_count = 0;
            qemu_chr_fe_accept_input(&uart->chr);
        }
        uart->regs[UART_FIFOCTRL / 4] = value & ~(uint32_t)UART_FIFOCTRL_RR;
        break;
    default:
        if (addr / 4 < UART_REGS) {
            uart->regs[addr / 4] = value;
        }
        break;
    }
    uart_update_irq(uart);
}

static const MemoryRegionOps uart_ops = {
    .read = uart_read,
    .write = uart_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 1, .max_access_size = 4},
};

static void uart_reset(AuUart *uart)
{
    memset(uart->regs, 0, sizeof(uart->regs));
    uart->rx_head = uart->rx_count = 0;
    uart->thre = false;
}

static void uart_init(AuUart *uart, int index, AuGpint *gpint, MemoryRegion *sysmem)
{
    static const int channels[UART_COUNT] = {CHANNEL_UART0, CHANNEL_UART1, CHANNEL_UART2, CHANNEL_UART3};
    Chardev *chr = serial_hd(index);
    uart->gpint = gpint;
    uart->channel = channels[index];
    if (chr) {
        qemu_chr_fe_init(&uart->chr, chr, &error_fatal);
        qemu_chr_fe_set_handlers(&uart->chr, uart_can_receive, uart_receive, NULL, NULL, uart, NULL, true);
    }
    g_autofree char *name = g_strdup_printf("au1300.uart%d", index);
    memory_region_init_io(&uart->mmio, NULL, &uart_ops, uart, name, UART_STRIDE);
    memory_region_add_subregion(sysmem, UART_BASE + index * UART_STRIDE, &uart->mmio);
}

/*
 * MICOM responder (machine option micom=on): stands in for the unit's microcontroller on UART1, which
 * MicomManager.exe opens as COM2: at 300 000 baud. The guest gives each answer 100 to 200 ms of virtual time, and
 * under -icount sleep=off virtual time jumps ahead while the guest idles, so the answers come from here, on the
 * virtual clock, and not from a process behind the character backend (which still receives what the guest sends).
 * Answers, as MicomManager reads them (CProtocol::ReadCommand and the CCmd senders):
 * - read (group 5: command = length wanted, payload = 32-bit item number): a group 0xD frame with the item's
 *   bytes, and no acknowledgement before it, which would release the caller with the previous answer's data;
 * - write (group 6: command = length, payload = item number then the bytes): the item is stored, then acknowledged;
 * - any other frame: the acknowledgement 0xA6. Manager 1, group 1, command 0, which MicomManager repeats once a
 *   second after restoring the DTC table, is also answered with the boot frame (group 2, command 0, two bytes of
 *   flags), after which it reads the unit's configuration and starts AppMain.
 * Items start from the table given with micom-table (format in micom.py); an absent item reads as zeros and is
 * reported once under -d unimp. A frame with a wrong XOR gets no answer and is reported under -d guest_errors.
 */

static void micom_put(Micom *m, const uint8_t *bytes, unsigned length)
{
    if (m->answer_length + length > MICOM_OUT) {
        qemu_log_mask(LOG_GUEST_ERROR, "medianav: MICOM answer queue full\n");
        return;
    }
    memcpy(m->answer + m->answer_length, bytes, length);
    m->answer_length += length;
}

static void micom_put_frame(Micom *m, uint8_t address, uint8_t command, const uint8_t *payload, unsigned length)
{
    uint8_t frame[MICOM_FRAME_MAX] = {MICOM_SYNC, address, command, length};
    memcpy(frame + 4, payload, length);
    uint8_t sum = 0;
    for (unsigned i = 0; i < 4 + length; i++) {
        sum ^= frame[i];
    }
    frame[4 + length] = sum;
    micom_put(m, frame, 5 + length);
}

static MicomItem *micom_item(Micom *m, uint8_t manager, uint32_t number, bool create)
{
    for (unsigned i = 0; i < m->item_count; i++) {
        if (m->items[i].manager == manager && m->items[i].number == number) {
            return &m->items[i];
        }
    }
    if (!create || m->item_count == MICOM_ITEMS) {
        return NULL;
    }
    MicomItem *item = &m->items[m->item_count++];
    memset(item, 0, sizeof(*item));
    item->manager = manager;
    item->number = number;
    return item;
}

static void micom_frame(Micom *m)
{
    const uint8_t *f = m->frame;
    unsigned length = f[3];
    uint8_t sum = 0;
    for (unsigned i = 0; i < 4 + length; i++) {
        sum ^= f[i];
    }
    if (sum != f[4 + length]) {
        qemu_log_mask(LOG_GUEST_ERROR, "medianav: MICOM frame %02x %02x %02x with XOR %02x, expected %02x\n", f[1],
                      f[2], f[3], f[4 + length], sum);
        return;
    }
    uint8_t manager = f[1] >> 4, group = f[1] & 0xf, command = f[2];
    uint32_t number = length >= 4 ? ldl_le_p(f + 4) : 0;
    if (group == MICOM_GROUP_READ && length >= 4) {
        uint8_t data[MICOM_READ_MAX] = {0};
        unsigned wanted = MIN(command, MICOM_READ_MAX);
        MicomItem *item = micom_item(m, manager, number, false);
        if (item) {
            memcpy(data, item->data, MIN(item->length, wanted));
        } else {
            qemu_log_mask(LOG_UNIMP, "medianav: MICOM item %u:0x%x (%u bytes) not in the table, read as zeros\n",
                          manager, number, wanted);
            item = micom_item(m, manager, number, true);
            if (item) {
                item->length = wanted;
            }
        }
        micom_put_frame(m, (manager << 4) | MICOM_GROUP_READ_DATA, wanted, data, wanted);
        return;
    }
    if (group == MICOM_GROUP_WRITE && length >= 4) {
        MicomItem *item = micom_item(m, manager, number, true);
        if (item) {
            item->length = length - 4;
            memcpy(item->data, f + 8, length - 4);
        } else {
            qemu_log_mask(LOG_GUEST_ERROR, "medianav: MICOM table full, item %u:0x%x not stored\n", manager, number);
        }
    }
    static const uint8_t ack = MICOM_ACK;
    micom_put(m, &ack, 1);
    if (group == MICOM_GROUP_COMMAND && manager == 1 && command == 0) {
        uint8_t flags[2];
        stw_le_p(flags, m->boot_flags);
        micom_put_frame(m, (1 << 4) | MICOM_GROUP_NOTIFY, 0, flags, sizeof(flags));
    }
}

static void micom_from_guest(Micom *m, uint8_t byte)
{
    if (!m->frame_length && byte != MICOM_SYNC) {
        qemu_log_mask(LOG_GUEST_ERROR, "medianav: MICOM byte 0x%02x outside a frame\n", byte);
        return;
    }
    m->frame[m->frame_length++] = byte;
    if (m->frame_length >= 4 && m->frame_length == 5u + m->frame[3]) {
        micom_frame(m);
        m->frame_length = 0;
        if (m->answer_length && !timer_pending(m->timer)) {
            timer_mod(m->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + MICOM_DELAY_NS);
        }
    }
}

/* Moves bytes from the outgoing queue into the receive FIFO while it has room. */
static void micom_pump(Micom *m)
{
    AuUart *uart = m->uart;
    while (m->out_count && uart->rx_count < UART_FIFO) {
        uart->rx[(uart->rx_head + uart->rx_count++) % UART_FIFO] = m->out[m->out_head];
        m->out_head = (m->out_head + 1) % MICOM_OUT;
        m->out_count--;
    }
}

static void micom_send(void *opaque)
{
    Micom *m = opaque;
    for (unsigned i = 0; i < m->answer_length && m->out_count < MICOM_OUT; i++) {
        m->out[(m->out_head + m->out_count++) % MICOM_OUT] = m->answer[i];
    }
    m->answer_length = 0;
    micom_pump(m);
    uart_update_irq(m->uart);
}

static void micom_reset(Micom *m)
{
    if (m->timer) {
        timer_del(m->timer);
    }
    m->frame_length = m->answer_length = m->out_head = m->out_count = 0;
}

/*
 * Table lines: "boot FLAGS" (hex) and "item MANAGER NUMBER BYTES" (decimal, hex, hex digits or "-" for none);
 * "#" starts a comment.
 */
static void micom_load(Micom *m, const char *path)
{
    g_autofree char *text = NULL;
    g_autoptr(GError) error = NULL;
    if (!g_file_get_contents(path, &text, NULL, &error)) {
        error_report("micom-table: %s", error->message);
        exit(1);
    }
    g_auto(GStrv) lines = g_strsplit(text, "\n", -1);
    for (int n = 0; lines[n]; n++) {
        char *line = g_strstrip(lines[n]);
        unsigned manager, number, flags;
        char hex[2 * 255 + 2];
        if (!*line || *line == '#') {
            continue;
        }
        if (sscanf(line, "boot %x", &flags) == 1 && flags <= 0xffff) {
            m->boot_flags = flags;
            continue;
        }
        size_t digits;
        if (sscanf(line, "item %u %x %511s", &manager, &number, hex) != 3 || manager > 15 ||
            (strcmp(hex, "-") && ((digits = strlen(hex)) % 2 || digits > 2 * 255))) {
            error_report("micom-table %s:%d: cannot read \"%s\"", path, n + 1, line);
            exit(1);
        }
        MicomItem *item = micom_item(m, manager, number, true);
        if (!item) {
            error_report("micom-table %s: more than %d items", path, MICOM_ITEMS);
            exit(1);
        }
        item->length = 0;
        for (const char *p = hex; strcmp(hex, "-") && *p; p += 2) {
            unsigned value;
            if (!g_ascii_isxdigit(p[0]) || !g_ascii_isxdigit(p[1]) || sscanf(p, "%2x", &value) != 1) {
                error_report("micom-table %s:%d: bad hex \"%s\"", path, n + 1, hex);
                exit(1);
            }
            item->data[item->length++] = value;
        }
    }
}

static bool micom_get_enabled(Object *obj, Error **errp)
{
    return medianav.micom.enabled;
}

static void micom_set_enabled(Object *obj, bool value, Error **errp)
{
    medianav.micom.enabled = value;
}

static char *micom_get_table(Object *obj, Error **errp)
{
    return g_strdup(medianav.micom.table ? medianav.micom.table : "");
}

static void micom_set_table(Object *obj, const char *value, Error **errp)
{
    g_free(medianav.micom.table);
    medianav.micom.table = g_strdup(value);
}

/*
 * GPINT: 128 channels in 4 banks of 32. An edge channel latches into int_pend until written one to clear; a level
 * channel's int_pend bit follows its input, so a source that drops while masked leaves nothing pending (the OAL's
 * DDMA dispatch reads the DDMA status in its ISR and has no case for an empty one). A pending and unmasked channel
 * drives the CPU line its configuration names.
 * pri_enc returns the lowest-numbered pending and unmasked channel, or 127.
 */

static void gpint_update(AuGpint *g)
{
    bool line[4] = {false};
    for (int ch = 0; ch < GPINT_CHANNELS; ch++) {
        uint32_t bit = 1u << (ch % 32);
        int mode = GPINT_CFG_MODE(g->cfg[ch]);
        if (mode == GPINT_MODE_HIGH || mode == GPINT_MODE_LOW) {
            if (g->input[ch] == (mode == GPINT_MODE_HIGH)) {
                g->pend[ch / 32] |= bit;
            } else {
                g->pend[ch / 32] &= ~bit;
            }
        }
        if (g->pend[ch / 32] & g->mask[ch / 32] & bit) {
            line[GPINT_CFG_LINE(g->cfg[ch])] = true;
        }
    }
    for (int i = 0; i < 4; i++) {
        qemu_set_irq(g->cpu_irq[i], line[i]);
    }
}

static void gpint_set_input(AuGpint *g, int ch, bool level)
{
    bool old = g->input[ch];
    int mode = GPINT_CFG_MODE(g->cfg[ch]);
    uint32_t bit = 1u << (ch % 32);
    g->input[ch] = level;
    if (level) {
        g->pin_val[ch / 32] |= bit;
    } else {
        g->pin_val[ch / 32] &= ~bit;
    }
    if ((mode == GPINT_MODE_RISE && !old && level) || (mode == GPINT_MODE_FALL && old && !level) ||
        (mode == GPINT_MODE_CHANGE && old != level)) {
        g->pend[ch / 32] |= bit;
    }
    gpint_update(g);
}

static void gpint_pulse(AuGpint *g, int ch)
{
    gpint_set_input(g, ch, true);
    gpint_set_input(g, ch, false);
}

static int gpint_priority(AuGpint *g)
{
    for (int bank = 0; bank < GPINT_BANKS; bank++) {
        uint32_t active = g->pend[bank] & g->mask[bank];
        if (active) {
            return bank * 32 + ctz32(active);
        }
    }
    return GPINT_NONE;
}

static uint64_t gpint_read(void *opaque, hwaddr addr, unsigned size)
{
    AuGpint *g = opaque;
    int bank = (addr & 0xf) / 4;
    if (addr >= GPINT_CFG && addr < GPINT_CFG + 4 * GPINT_CHANNELS) {
        return g->cfg[(addr - GPINT_CFG) / 4];
    }
    switch (addr & ~0xf) {
    case GPINT_PIN_VAL:
        return g->pin_val[bank];
    case GPINT_INT_PEND:
        return g->pend[bank];
    case GPINT_INT_MASK:
    case GPINT_INT_MASKCLR:
        return g->mask[bank];
    case GPINT_RESET_VAL:
        return 0;
    }
    if (addr == GPINT_PRI_ENC) {
        return gpint_priority(g);
    }
    if (addr == GPINT_DMA_SEL) {
        return g->dma_sel;
    }
    unimp_log("read ", GPINT_BASE + addr, size, 0);
    return 0;
}

static void gpint_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuGpint *g = opaque;
    int bank = (addr & 0xf) / 4;
    if (addr >= GPINT_CFG && addr < GPINT_CFG + 4 * GPINT_CHANNELS) {
        g->cfg[(addr - GPINT_CFG) / 4] = value;
        gpint_update(g);
        return;
    }
    switch (addr & ~0xf) {
    case GPINT_PIN_VAL:
        g->pin_val[bank] |= value;
        return;
    case GPINT_PIN_VALCLR:
        g->pin_val[bank] &= ~value;
        return;
    case GPINT_INT_PEND:
        g->pend[bank] &= ~value;
        gpint_update(g);
        return;
    case GPINT_INT_MASK:
        g->mask[bank] |= value;
        gpint_update(g);
        return;
    case GPINT_INT_MASKCLR:
        g->mask[bank] &= ~value;
        gpint_update(g);
        return;
    case GPINT_DEV_SEL:
        g->dev_sel[bank] |= value;
        return;
    case GPINT_DEV_SELCLR:
        g->dev_sel[bank] &= ~value;
        return;
    }
    if (addr == GPINT_DMA_SEL) {
        g->dma_sel = value;
        return;
    }
    unimp_log("write", GPINT_BASE + addr, size, value);
}

static const MemoryRegionOps gpint_ops = {
    .read = gpint_read,
    .write = gpint_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

/*
 * System block. The RTC and TOY counters run from the 32.768 kHz oscillator, divided by trim + 1 unless the
 * bypass bit is set, and only while their enable bit is set. Every increment raises the tick channel; reaching
 * a match register raises the match channel.
 */

static uint64_t counter_period_ns(AuSys *s, bool rtc)
{
    uint32_t enable = rtc ? CNTRCTRL_REN : CNTRCTRL_TEN;
    uint32_t bypass = rtc ? CNTRCTRL_BRT : CNTRCTRL_BTT;
    if (!(s->cntrctrl & enable) || !(s->cntrctrl & CNTRCTRL_EO)) {
        return 0;
    }
    uint64_t divisor = (s->cntrctrl & bypass) ? 1 : (uint64_t)s->regs[(rtc ? SYS_RTCTRIM : SYS_TOYTRIM) / 4] + 1;
    return muldiv64(divisor, NANOSECONDS_PER_SECOND, OSC_HZ);
}

static uint32_t counter_value(AuSys *s, AuCounter *c, bool rtc, int64_t now)
{
    uint64_t period = counter_period_ns(s, rtc);
    if (!period) {
        return c->base;
    }
    return c->base + (uint32_t)((now - c->ref_ns) / period);
}

/* Fixes the current value as the new base, before the rate or the value changes. */
static void counter_rebase(AuSys *s, AuCounter *c, bool rtc, int64_t now)
{
    c->base = counter_value(s, c, rtc, now);
    c->ref_ns = now;
}

static void sys_schedule(AuSys *s)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t next = INT64_MAX;
    for (int rtc = 0; rtc < 2; rtc++) {
        AuCounter *c = rtc ? &s->rtc : &s->toy;
        uint64_t period = counter_period_ns(s, rtc);
        if (period) {
            int64_t elapsed = now - c->ref_ns;
            next = MIN(next, c->ref_ns + (elapsed / period + 1) * period);
        }
    }
    if (next == INT64_MAX) {
        timer_del(s->timer);
    } else {
        timer_mod(s->timer, next);
    }
}

static void counter_advance(AuSys *s, AuCounter *c, bool rtc, uint32_t before, uint32_t after)
{
    if (before == after) {
        return;
    }
    gpint_pulse(s->gpint, rtc ? CHANNEL_RTCTICK : CHANNEL_TOYTICK);
    for (int i = 0; i < 3; i++) {
        /* Match when the counter passed the value since the last check (unsigned distance). */
        if (c->match[i] - before - 1 < after - before) {
            gpint_pulse(s->gpint, (rtc ? CHANNEL_RTCMATCH0 : CHANNEL_TOYMATCH0) + i);
        }
    }
}

static void sys_tick(void *opaque)
{
    AuSys *s = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    for (int rtc = 0; rtc < 2; rtc++) {
        AuCounter *c = rtc ? &s->rtc : &s->toy;
        uint32_t value = counter_value(s, c, rtc, now);
        counter_advance(s, c, rtc, c->last, value);
        c->last = value;
    }
    sys_schedule(s);
}

static uint64_t sys_read(void *opaque, hwaddr addr, unsigned size)
{
    AuSys *s = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    switch (addr) {
    case SYS_CNTRCTRL:
        /* The oscillator is stable as soon as it is enabled. */
        return s->cntrctrl | ((s->cntrctrl & CNTRCTRL_EO) ? CNTRCTRL_32S : 0);
    case SYS_TOYREAD:
        return counter_value(s, &s->toy, false, now);
    case SYS_RTCREAD:
        return counter_value(s, &s->rtc, true, now);
    case SYS_TOYMATCH0 ... SYS_TOYMATCH2:
        return s->toy.match[(addr - SYS_TOYMATCH0) / 4];
    case SYS_RTCMATCH0 ... SYS_RTCMATCH2:
        return s->rtc.match[(addr - SYS_RTCMATCH0) / 4];
    }
    if (addr / 4 < SYS_REGS) {
        return s->regs[addr / 4];
    }
    unimp_log("read ", SYS_BASE + addr, size, 0);
    return 0;
}

static void sys_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuSys *s = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    switch (addr) {
    case SYS_CNTRCTRL:
    case SYS_TOYTRIM:
    case SYS_RTCTRIM:
        counter_rebase(s, &s->toy, false, now);
        counter_rebase(s, &s->rtc, true, now);
        if (addr == SYS_CNTRCTRL) {
            s->cntrctrl = value & CNTRCTRL_WRITABLE;
        } else {
            s->regs[addr / 4] = value;
        }
        break;
    case SYS_TOYWRITE:
        s->toy.base = s->toy.last = value;
        s->toy.ref_ns = now;
        break;
    case SYS_RTCWRITE:
        s->rtc.base = s->rtc.last = value;
        s->rtc.ref_ns = now;
        break;
    case SYS_TOYMATCH0 ... SYS_TOYMATCH2:
        s->toy.match[(addr - SYS_TOYMATCH0) / 4] = value;
        break;
    case SYS_RTCMATCH0 ... SYS_RTCMATCH2:
        s->rtc.match[(addr - SYS_RTCMATCH0) / 4] = value;
        break;
    case SYS_TOYREAD:
    case SYS_RTCREAD:
        unimp_log("write", SYS_BASE + addr, size, value);
        return;
    default:
        if (addr / 4 < SYS_REGS) {
            s->regs[addr / 4] = value;
        } else {
            unimp_log("write", SYS_BASE + addr, size, value);
        }
        return;
    }
    sys_schedule(s);
}

static const MemoryRegionOps sys_ops = {
    .read = sys_read,
    .write = sys_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void sys_reset(AuSys *s)
{
    memset(s->regs, 0, sizeof(s->regs));
    s->regs[SYS_CPUPLL / 4] = CPUPLL_DEFAULT;
    s->cntrctrl = 0;
    memset(&s->toy, 0, sizeof(s->toy));
    memset(&s->rtc, 0, sizeof(s->rtc));
    timer_del(s->timer);
}

/*
 * LCD. Registers keep what is written, in any access size: the driver uses lwl/lwr and swl/swr, which QEMU
 * performs as one word read and byte writes. Interrupt status: SA latches when SEN rises, SD when it falls; while the
 * screen is on, SS at the start of each 60 Hz frame's vertical blank and SA at its end; SD also reads as 1 for as
 * long as the screen is off, because the driver clears the status and then waits for SD after clearing SEN, even
 * when SEN was already clear. That level behaviour, the frame rate and the blank's length are a model choice, not
 * taken from a datasheet.
 *
 * Display: the enabled windows are drawn over the background colour in ascending priority (higher priority on
 * top), each from its buffer in physical memory (winbuf1 when double buffering selects it), with the line length in
 * bytes from winctrl2. A window in colour key mode 3 (how EGL sets its plane up under a window that is not topmost)
 * shows only where the pixel composed below it equals the key under the key mask; the two other key modes are logged
 * and drawn without key. Formats: the 16-bit ones (all read as RGB565) and 24/32 bits (xRGB); palette formats are
 * not drawn.
 */

static uint32_t lcd_status(AuLcd *l)
{
    return l->status | ((l->regs[LCD_SCREEN / 4] & LCD_SCREEN_SEN) ? 0 : LCD_INT_SD);
}

static void lcd_update_irq(AuLcd *l)
{
    gpint_set_input(l->gpint, CHANNEL_LCD, (l->status & l->regs[LCD_INTENABLE / 4]) != 0);
}

/*
 * Each frame starts with the vertical blank (SS), then active video (SA). The display driver waits for the end of
 * the blank (Au12::InVBlank in the BSP's display.cpp: SS enters it, SA leaves it), so both come at every frame.
 */
static void lcd_frame(void *opaque)
{
    AuLcd *l = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    l->vblank = !l->vblank;
    l->status |= l->vblank ? LCD_INT_SS : LCD_INT_SA;
    lcd_update_irq(l);
    timer_mod(l->frame, now + (l->vblank ? LCD_VBLANK_NS : LCD_FRAME_NS - LCD_VBLANK_NS));
}

static uint64_t lcd_read(void *opaque, hwaddr addr, unsigned size)
{
    AuLcd *l = opaque;
    hwaddr reg = addr & ~3;
    uint32_t value = reg == LCD_INTSTATUS ? lcd_status(l) : l->regs[reg / 4];
    return extract32(value, (addr & 3) * 8, size * 8);
}

static void lcd_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuLcd *l = opaque;
    hwaddr reg = addr & ~3;
    unsigned shift = (addr & 3) * 8;
    uint32_t mask = (size == 4 ? UINT32_MAX : (1u << (size * 8)) - 1) << shift;
    uint32_t bits = ((uint32_t)value << shift) & mask;
    if (reg == LCD_INTSTATUS) {
        l->status &= ~bits;
        lcd_update_irq(l);
        return;
    }
    uint32_t old = l->regs[reg / 4];
    uint32_t new = (old & ~mask) | bits;
    l->regs[reg / 4] = new;
    if (reg == LCD_SCREEN && ((old ^ new) & LCD_SCREEN_SEN)) {
        if (new & LCD_SCREEN_SEN) {
            l->status |= LCD_INT_SA;
            l->vblank = false;
            timer_mod(l->frame, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + LCD_FRAME_NS - LCD_VBLANK_NS);
        } else {
            l->status |= LCD_INT_SD;
            timer_del(l->frame);
        }
        lcd_update_irq(l);
    } else if (reg == LCD_INTENABLE) {
        lcd_update_irq(l);
    }
}

static const MemoryRegionOps lcd_ops = {
    .read = lcd_read,
    .write = lcd_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 1, .max_access_size = 4},
    .impl = {.min_access_size = 1, .max_access_size = 4},
};

/* Bytes per pixel of a window format, 0 for the palette formats that are not drawn. */
static unsigned lcd_bytes_per_pixel(unsigned frm)
{
    if (frm == LCD_FRM_24BPP || frm == LCD_FRM_32BPP) {
        return 4;
    }
    return frm >= 5 && frm <= 11 ? 2 : 0;
}

static uint32_t lcd_pixel(const uint8_t *p, unsigned bytes)
{
    if (bytes == 4) {
        return ldl_le_p(p) & 0xffffff;
    }
    uint32_t v = lduw_le_p(p);
    uint32_t r = (v >> 11) & 31, g = (v >> 5) & 63, b = v & 31;
    return ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2);
}

static void lcd_draw_window(AuLcd *l, int win, uint8_t *dst, int stride, int width, int height)
{
    const uint32_t *w = &l->regs[(LCD_WINDOW0 + win * LCD_WINDOW_STRIDE) / 4];
    uint32_t ctrl0 = w[LCD_WINCTRL0 / 4], ctrl1 = w[LCD_WINCTRL1 / 4], ctrl2 = w[LCD_WINCTRL2 / 4];
    unsigned bytes = lcd_bytes_per_pixel((ctrl1 >> 25) & 0xf);
    if (!bytes) {
        qemu_log_mask(LOG_UNIMP, "medianav: LCD window %d format %u not drawn\n", win, (ctrl1 >> 25) & 0xf);
        return;
    }
    int ox = (ctrl0 >> 21) & 0x7ff, oy = (ctrl0 >> 10) & 0x7ff;
    int cols = MIN((int)((ctrl1 >> 11) & 0x7ff) + 1, width - ox);
    int rows = MIN((int)(ctrl1 & 0x7ff) + 1, height - oy);
    uint32_t line = (ctrl2 >> 8) & 0x1fff;
    bool second = (w[LCD_WINBUFCTRL / 4] & LCD_WINBUFCTRL_DB) && (w[LCD_WINBUFCTRL / 4] & LCD_WINBUFCTRL_DBN);
    hwaddr buf = w[second ? LCD_WINBUF1 / 4 : LCD_WINBUF0 / 4];
    if (cols <= 0 || rows <= 0) {
        return;
    }
    unsigned mode = LCD_WINCTRL2_CKMODE(ctrl2);
    bool keyed = mode == LCD_CKMODE_THIS_WINDOW;
    if (mode != LCD_CKMODE_OFF && !keyed) {
        qemu_log_mask(LOG_UNIMP, "medianav: LCD window %d colour key mode %u not modelled\n", win, mode);
    }
    uint32_t mask = keyed ? l->regs[LCD_COLORKEYMSK / 4] & 0xffffff : 0;
    uint32_t key = l->regs[LCD_COLORKEY / 4] & mask;
    g_autofree uint8_t *src = g_malloc(cols * bytes);
    for (int y = 0; y < rows; y++) {
        cpu_physical_memory_read(buf + (hwaddr)y * line, src, cols * bytes);
        uint32_t *out = (uint32_t *)(dst + (oy + y) * stride) + ox;
        for (int x = 0; x < cols; x++) {
            if (!keyed || (out[x] & mask) == key) {
                out[x] = lcd_pixel(src + x * bytes, bytes);
            }
        }
    }
}

static void lcd_gfx_update(void *opaque)
{
    AuLcd *l = opaque;
    uint32_t screen = l->regs[LCD_SCREEN / 4];
    int width = ((screen >> 19) & 0x7ff) + 1, height = ((screen >> 8) & 0x7ff) + 1;
    DisplaySurface *surface = qemu_console_surface(l->con);
    if (surface_width(surface) != width || surface_height(surface) != height) {
        qemu_console_resize(l->con, width, height);
        surface = qemu_console_surface(l->con);
    }
    if (!l->cursor_defined) {
        /*
         * Host-side pointer for display clients (VNC): the client draws it where the pointer is, over the picture.
         * The guest has no cursor hardware and never sees it; it is not in the surface, so not in a screendump.
         * Defined at the first refresh, when the display listeners exist (VNC builds its cursor mask then).
         */
        QEMUCursor *cursor = cursor_builtin_left_ptr();
        dpy_cursor_define(l->con, cursor);
        cursor_unref(cursor);
        l->cursor_defined = true;
    }
    uint8_t *dst = surface_data(surface);
    int stride = surface_stride(surface);
    bool on = screen & LCD_SCREEN_SEN;
    uint32_t back = on ? l->regs[LCD_BACKCOLOR / 4] & 0xffffff : 0;
    for (int y = 0; y < height; y++) {
        uint32_t *row = (uint32_t *)(dst + y * stride);
        for (int x = 0; x < width; x++) {
            row[x] = back;
        }
    }
    uint32_t enabled = l->regs[LCD_WINENABLE / 4];
    for (int pri = 0; on && pri < 4; pri++) {
        for (int win = 0; win < LCD_WINDOWS; win++) {
            uint32_t ctrl1 = l->regs[(LCD_WINDOW0 + win * LCD_WINDOW_STRIDE + LCD_WINCTRL1) / 4];
            if ((enabled & (1u << win)) && (ctrl1 >> 30) == pri) {
                lcd_draw_window(l, win, dst, stride, width, height);
            }
        }
    }
    dpy_gfx_update_full(l->con);
}

static const GraphicHwOps lcd_gfx_ops = {
    .gfx_update = lcd_gfx_update,
};

static void lcd_reset(AuLcd *l)
{
    memset(l->regs, 0, sizeof(l->regs));
    l->status = 0;
    l->vblank = false;
    timer_del(l->frame);
}

/*
 * eMMC card. Identification as the SD bus driver of the BSP runs it: CMD5 and CMD8 in idle state go unanswered,
 * CMD1 returns a ready OCR with sector addressing, then CMD2, CMD3, CMD9, CMD7; in transfer state CMD8 sends the
 * EXT_CSD, whose SEC_COUNT gives the capacity, and CMD6 writes one EXT_CSD byte. Manufacturer ID 0xFE is the value
 * of HKLM\LGE\SystemInfo\eMMCID in the unit's registry; the other CID, CSD and EXT_CSD fields are plausible values
 * for an eMMC 4.41 part, not the unit's. Multiple block transfers are open-ended and run until CMD12.
 */

static uint8_t crc7(const uint8_t *data, size_t len)
{
    uint8_t crc = 0;
    for (size_t i = 0; i < len; i++) {
        for (int bit = 7; bit >= 0; bit--) {
            bool in = ((data[i] >> bit) & 1) ^ ((crc >> 6) & 1);
            crc = (crc << 1) & 0x7f;
            if (in) {
                crc ^= 0x09;
            }
        }
    }
    return crc;
}

/* Stores value into the big-endian register reg at bit position lsb (bit 0 is the last bit of byte 15). */
static void reg_set_bits(uint8_t *reg, int lsb, int width, uint32_t value)
{
    for (int i = 0; i < width; i++) {
        int bit = lsb + i, byte = 15 - bit / 8;
        if ((value >> i) & 1) {
            reg[byte] |= 1u << (bit % 8);
        } else {
            reg[byte] &= ~(1u << (bit % 8));
        }
    }
}

static void emmc_init_registers(Emmc *c)
{
    memset(c->cid, 0, sizeof(c->cid));
    reg_set_bits(c->cid, 120, 8, 0xfe);       /* MID */
    reg_set_bits(c->cid, 112, 2, 1);          /* CBX: BGA */
    reg_set_bits(c->cid, 104, 8, 0);          /* OID */
    static const char pnm[] = "MNAV4G";
    for (int i = 0; i < 6; i++) {
        reg_set_bits(c->cid, 96 - 8 * i, 8, (uint8_t)pnm[i]);
    }
    reg_set_bits(c->cid, 48, 8, 0x10);        /* PRV */
    reg_set_bits(c->cid, 16, 32, 0x4d4e4156); /* PSN */
    reg_set_bits(c->cid, 8, 8, 0x3d);         /* MDT */
    c->cid[15] = crc7(c->cid, 15) << 1 | 1;

    memset(c->csd, 0, sizeof(c->csd));
    reg_set_bits(c->csd, 126, 2, 2);     /* CSD_STRUCTURE 1.2 */
    reg_set_bits(c->csd, 122, 4, 4);     /* SPEC_VERS 4.x */
    reg_set_bits(c->csd, 112, 8, 0x27);  /* TAAC */
    reg_set_bits(c->csd, 104, 8, 0x01);  /* NSAC */
    reg_set_bits(c->csd, 96, 8, 0x32);   /* TRAN_SPEED 26 MHz */
    reg_set_bits(c->csd, 84, 12, 0x0f5); /* CCC: classes 0, 2, 4, 5, 6, 7 */
    reg_set_bits(c->csd, 80, 4, 9);      /* READ_BL_LEN 512 */
    reg_set_bits(c->csd, 62, 12, 0xfff); /* C_SIZE: capacity in EXT_CSD */
    reg_set_bits(c->csd, 59, 3, 7);
    reg_set_bits(c->csd, 56, 3, 7);
    reg_set_bits(c->csd, 53, 3, 7);
    reg_set_bits(c->csd, 50, 3, 7);
    reg_set_bits(c->csd, 47, 3, 7);      /* C_SIZE_MULT */
    reg_set_bits(c->csd, 42, 5, 0x1f);   /* ERASE_GRP_SIZE */
    reg_set_bits(c->csd, 37, 5, 0x1f);   /* ERASE_GRP_MULT */
    reg_set_bits(c->csd, 31, 1, 1);      /* WP_GRP_ENABLE */
    reg_set_bits(c->csd, 26, 3, 2);      /* R2W_FACTOR */
    reg_set_bits(c->csd, 22, 4, 9);      /* WRITE_BL_LEN 512 */
    reg_set_bits(c->csd, 14, 1, 1);      /* COPY; FILE_FORMAT_GRP and FILE_FORMAT 0: FAT with partition table */
    c->csd[15] = crc7(c->csd, 15) << 1 | 1;

    memset(c->ext_csd, 0, sizeof(c->ext_csd));
    c->ext_csd[EXT_CSD_REV] = 5;
    c->ext_csd[EXT_CSD_STRUCTURE] = 2;
    c->ext_csd[EXT_CSD_CARD_TYPE] = 3; /* 26 and 52 MHz */
    stl_le_p(&c->ext_csd[EXT_CSD_SEC_COUNT], (uint32_t)c->sectors);
    c->ext_csd[EXT_CSD_S_CMD_SET] = 1;
}

static void emmc_reset(Emmc *c)
{
    c->state = EMMC_IDLE;
    c->rca = 0;
    c->erase_start = c->erase_end = 0;
    emmc_init_registers(c);
}

/* The 128-bit register reg as the SD controller presents an R2 response: SD_RESP0 holds bits 39:8. */
static void sd_r2(uint32_t *resp, const uint8_t *reg)
{
    resp[0] = ldl_be_p(reg + 11);
    resp[1] = ldl_be_p(reg + 7);
    resp[2] = ldl_be_p(reg + 3);
    resp[3] = 0x3f000000u | reg[0] << 16 | reg[1] << 8 | reg[2];
}

static uint32_t emmc_r1(Emmc *c)
{
    return (uint32_t)c->state << 9 | EMMC_R1_READY_FOR_DATA;
}

static void sd_update_irq(AuSd *s);
static void ddma_kick(AuDdma *d);

static uint32_t sd_status(AuSd *s)
{
    uint32_t st = s->status | SD_ST_DCRCW_NONE;
    if (s->dir == SD_DATA_READ) {
        st |= SD_ST_DB;
        if (s->buf_pos < s->buf_len || s->blocks_left) {
            st |= SD_ST_NE | SD_ST_RH;
        }
    } else {
        st |= SD_ST_TE | SD_ST_TA | SD_ST_TH;
        if (s->dir == SD_DATA_WRITE) {
            st |= SD_ST_DB;
        }
    }
    if (s->cmd & SD_CMD_GO) {
        st |= SD_ST_CB;
    }
    return st;
}

static void sd_update_irq(AuSd *s)
{
    bool level = (s->config & SD_CONFIG_I) && (sd_status(s) & s->config & SD_INT_SOURCES);
    gpint_set_input(s->gpint, CHANNEL_SD0, level);
}

static void sd_end_data(AuSd *s)
{
    s->dir = SD_DATA_NONE;
    s->blocks_left = 0;
    s->buf_pos = s->buf_len = 0;
    s->status |= SD_ST_DD;
    if (s->card.state == EMMC_DATA || s->card.state == EMMC_RCV) {
        s->card.state = EMMC_TRAN;
    }
}

/* Loads the next block of a read into buf; false when the read cannot go on. */
static bool sd_load_block(AuSd *s)
{
    s->buf_pos = 0;
    s->buf_len = s->block_size;
    s->blocks_left--;
    if (s->source == SD_SRC_EXT_CSD) {
        memcpy(s->buf, s->card.ext_csd, MIN(s->block_size, sizeof(s->card.ext_csd)));
        return true;
    }
    if (!s->card.blk || s->next_sector >= s->card.sectors ||
        blk_pread(s->card.blk, s->next_sector * 512, s->block_size, s->buf, 0) < 0) {
        qemu_log_mask(LOG_GUEST_ERROR, "medianav: eMMC read of sector %" PRIu64 " failed\n", s->next_sector);
        memset(s->buf, 0, s->block_size);
    }
    s->next_sector += s->block_size / 512;
    return true;
}

/* Bytes of the read data phase still to come out of the receive port. */
static uint32_t sd_rx_avail(AuSd *s)
{
    if (s->dir != SD_DATA_READ) {
        return 0;
    }
    return MIN(s->buf_len - s->buf_pos + s->blocks_left * s->block_size, UINT32_MAX);
}

static void sd_rx_pop(AuSd *s, uint8_t *dst, uint32_t len)
{
    while (len && s->dir == SD_DATA_READ) {
        if (s->buf_pos == s->buf_len) {
            if (!s->blocks_left) {
                break;
            }
            sd_load_block(s);
        }
        uint32_t n = MIN(len, s->buf_len - s->buf_pos);
        memcpy(dst, s->buf + s->buf_pos, n);
        s->buf_pos += n;
        dst += n;
        len -= n;
        if (s->buf_pos == s->buf_len && !s->blocks_left) {
            sd_end_data(s);
        }
    }
    memset(dst, 0, len);
}

static uint32_t sd_tx_space(AuSd *s)
{
    if (s->dir != SD_DATA_WRITE) {
        return 0;
    }
    return MIN(s->block_size - s->buf_len + s->blocks_left * s->block_size, UINT32_MAX);
}

static void sd_tx_push(AuSd *s, const uint8_t *src, uint32_t len)
{
    while (len && s->dir == SD_DATA_WRITE) {
        uint32_t n = MIN(len, s->block_size - s->buf_len);
        memcpy(s->buf + s->buf_len, src, n);
        s->buf_len += n;
        src += n;
        len -= n;
        if (s->buf_len < s->block_size) {
            continue;
        }
        if (!s->card.blk || s->next_sector >= s->card.sectors ||
            blk_pwrite(s->card.blk, s->next_sector * 512, s->block_size, s->buf, 0) < 0) {
            qemu_log_mask(LOG_GUEST_ERROR, "medianav: eMMC write of sector %" PRIu64 " failed\n", s->next_sector);
        }
        s->next_sector += s->block_size / 512;
        s->buf_len = 0;
        if (!s->blocks_left) {
            sd_end_data(s);
        } else {
            s->blocks_left--;
        }
    }
}

/*
 * Runs the command in SD_CMD/SD_CMDARG on the card. Returns false when the card does not answer. A data command
 * sets up the data phase from the controller's transfer type and SD_BLKSIZE.
 */
static bool emmc_command(AuSd *s, uint32_t *resp)
{
    Emmc *c = &s->card;
    unsigned index = SD_CMD_CI(s->cmd), ct = SD_CMD_CT(s->cmd);
    uint32_t arg = s->cmdarg;
    bool write = false;
    int source = SD_SRC_IMAGE;

    if (!c->blk) {
        return false;
    }
    memset(resp, 0, 4 * sizeof(*resp));
    switch (index) {
    case 0:
        emmc_reset(c);
        return true;
    case 5:
    case 55:
        return false; /* SDIO and SD application commands: an eMMC stays silent */
    case 1:
        if (c->state != EMMC_IDLE && c->state != EMMC_READY) {
            return false;
        }
        c->state = EMMC_READY;
        resp[0] = EMMC_OCR;
        return true;
    case 2:
        if (c->state != EMMC_READY) {
            return false;
        }
        c->state = EMMC_IDENT;
        sd_r2(resp, c->cid);
        return true;
    case 3:
        if (c->state != EMMC_IDENT) {
            return false;
        }
        resp[0] = emmc_r1(c);
        c->rca = arg >> 16;
        c->state = EMMC_STBY;
        return true;
    case 7:
        resp[0] = emmc_r1(c);
        if ((arg >> 16) == c->rca && c->state == EMMC_STBY) {
            c->state = EMMC_TRAN;
        } else if ((arg >> 16) != c->rca && c->state == EMMC_TRAN) {
            c->state = EMMC_STBY;
            return false; /* a deselected card does not answer */
        }
        return true;
    case 9:
    case 10:
        if (c->state != EMMC_STBY || (arg >> 16) != c->rca) {
            return false;
        }
        sd_r2(resp, index == 9 ? c->csd : c->cid);
        return true;
    case 6:
        if (c->state != EMMC_TRAN) {
            return false;
        }
        resp[0] = emmc_r1(c);
        if (((arg >> 24) & 3) == 3) { /* write byte */
            unsigned idx = (arg >> 16) & 0xff;
            if (idx == EXT_CSD_BUS_WIDTH || idx == EXT_CSD_HS_TIMING) {
                c->ext_csd[idx] = (arg >> 8) & 0xff;
            }
        }
        return true;
    case 8:
        if (c->state != EMMC_TRAN) {
            return false; /* SEND_IF_COND of SD cards: an eMMC stays silent */
        }
        source = SD_SRC_EXT_CSD;
        break;
    case 12:
        resp[0] = emmc_r1(c);
        if (s->dir != SD_DATA_NONE) {
            s->dir = SD_DATA_NONE;
            s->blocks_left = 0;
            s->buf_pos = s->buf_len = 0;
            c->state = EMMC_TRAN;
        }
        return true;
    case 13:
        if ((arg >> 16) != c->rca || c->state < EMMC_STBY) {
            return false;
        }
        resp[0] = emmc_r1(c);
        return true;
    case 16:
    case 23:
        if (c->state != EMMC_TRAN) {
            return false;
        }
        resp[0] = emmc_r1(c);
        return true;
    case 17:
    case 18:
    case 24:
    case 25:
        if (c->state != EMMC_TRAN) {
            return false;
        }
        write = index >= 24;
        break;
    case 35:
    case 36:
        if (c->state != EMMC_TRAN) {
            return false;
        }
        resp[0] = emmc_r1(c);
        if (index == 35) {
            c->erase_start = arg;
        } else {
            c->erase_end = arg;
        }
        return true;
    case 38:
        if (c->state != EMMC_TRAN) {
            return false;
        }
        resp[0] = emmc_r1(c);
        if (c->erase_end >= c->erase_start && c->erase_end < c->sectors) {
            blk_pwrite_zeroes(c->blk, (int64_t)c->erase_start * 512,
                              ((int64_t)c->erase_end - c->erase_start + 1) * 512, 0);
        }
        return true;
    default:
        qemu_log_mask(LOG_UNIMP, "medianav: eMMC command %u (arg 0x%08x) not modelled\n", index, arg);
        if (c->state == EMMC_IDLE) {
            return false;
        }
        resp[0] = emmc_r1(c) | EMMC_R1_ILLEGAL_COMMAND;
        return true;
    }

    /* Data commands. */
    resp[0] = emmc_r1(c);
    uint32_t block_size = (s->blksize & 0x3ff) + 1;
    bool open_ended = ct == SD_CT_MBR || ct == SD_CT_MBW;
    /*
     * Open-ended transfer: the card streams blocks until CMD12, past the end of the image as zeros (logged). The
     * SDIO driver relies on it, since its last receive DMA buffer can be larger than what is left of the request.
     */
    uint64_t blocks = open_ended ? UINT32_MAX : 1;
    uint64_t first_sectors = block_size / 512;
    if (source == SD_SRC_IMAGE && (block_size % 512 || arg + first_sectors > c->sectors)) {
        resp[0] |= EMMC_R1_OUT_OF_RANGE;
        s->status |= SD_ST_DT; /* no data will follow */
        return true;
    }
    s->dir = write ? SD_DATA_WRITE : SD_DATA_READ;
    s->source = source;
    s->block_size = block_size;
    s->next_sector = arg;
    s->buf_pos = s->buf_len = 0;
    s->blocks_left = write ? blocks - 1 : blocks;
    c->state = write ? EMMC_RCV : EMMC_DATA;
    return true;
}

static void sd_cmd_done(void *opaque)
{
    AuSd *s = opaque;
    uint32_t resp[4];
    if (emmc_command(s, resp)) {
        memcpy(s->resp, resp, sizeof(resp));
        s->status |= SD_ST_CR;
    } else {
        s->status |= SD_ST_RAT;
    }
    s->cmd = (s->cmd & ~SD_CMD_GO) | SD_CMD_RY;
    sd_update_irq(s);
    ddma_kick(s->ddma);
}

static uint64_t sd_read(void *opaque, hwaddr addr, unsigned size)
{
    AuSd *s = opaque;
    switch (addr) {
    case SD_RXPORT: {
        uint8_t b[4] = {0};
        unsigned n = (s->config2 & SD_CONFIG2_DP) ? 4 : 1;
        sd_rx_pop(s, b, n);
        sd_update_irq(s);
        return ldl_le_p(b);
    }
    case SD_CONFIG:
        return s->config;
    case SD_ENABLE:
        return s->enable;
    case SD_CONFIG2:
        return s->config2;
    case SD_BLKSIZE:
        return s->blksize;
    case SD_STATUS:
        return sd_status(s);
    case SD_DEBUG:
        return s->debug;
    case SD_CMD:
        return s->cmd;
    case SD_CMDARG:
        return s->cmdarg;
    case SD_RESP3 ... SD_RESP0:
        return s->resp[(SD_RESP0 - addr) / 4];
    case SD_TIMEOUT:
        return s->timeout;
    }
    unimp_log("read ", SD0_BASE + addr, size, 0);
    return 0;
}

static void sd_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuSd *s = opaque;
    switch (addr) {
    case SD_TXPORT: {
        uint8_t b[4];
        stl_le_p(b, value);
        sd_tx_push(s, b, (s->config2 & SD_CONFIG2_DP) ? 4 : 1);
        break;
    }
    case SD_CONFIG:
        s->config = value;
        break;
    case SD_ENABLE:
        s->enable = value;
        if (!(value & SD_ENABLE_R)) { /* reset held: state machines and FIFOs cleared */
            timer_del(s->cmd_timer);
            s->dir = SD_DATA_NONE;
            s->blocks_left = 0;
            s->buf_pos = s->buf_len = 0;
            s->status = 0;
            s->cmd = 0;
        }
        break;
    case SD_CONFIG2:
        s->config2 = value;
        break;
    case SD_BLKSIZE:
        s->blksize = value;
        break;
    case SD_STATUS:
        s->status &= ~(uint32_t)value;
        break;
    case SD_DEBUG:
        s->debug = value;
        break;
    case SD_CMD:
        s->cmd = value & ~SD_CMD_RY;
        if (value & SD_CMD_GO) {
            timer_mod(s->cmd_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + SD_CMD_NS);
        }
        break;
    case SD_CMDARG:
        s->cmdarg = value;
        break;
    case SD_TIMEOUT:
        s->timeout = value;
        break;
    default:
        unimp_log("write", SD0_BASE + addr, size, value);
        return;
    }
    sd_update_irq(s);
}

static const MemoryRegionOps sd_ops = {
    .read = sd_read,
    .write = sd_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void sd_reset(AuSd *s)
{
    timer_del(s->cmd_timer);
    s->config = s->enable = s->config2 = s->blksize = s->status = s->debug = 0;
    s->cmd = s->cmdarg = s->timeout = 0;
    memset(s->resp, 0, sizeof(s->resp));
    s->dir = SD_DATA_NONE;
    s->blocks_left = 0;
    s->buf_pos = s->buf_len = 0;
    emmc_reset(&s->card);
}

/*
 * DDMA. An enabled channel walks its descriptor ring from des_ptr: a descriptor with the valid bit moves its byte
 * count from source to destination, then the channel clears the valid bit, raises its interrupt if the descriptor
 * asks for it and moves des_ptr to the next descriptor. Memory sides (device ID "always high") increment; the SD0
 * FIFOs feed or drain at the pace of the SD data phase, so a descriptor can stay half done until the card has more.
 * The I2S transmit FIFOs of PSC0 and PSC2 drop their data and their receive FIFOs give zeros, at the pace of the
 * audio stream. The status register reads halted while the channel is disabled. Other device IDs are not
 * modelled: their channels stay put and are reported once with -d unimp.
 */

static bool ddma_is_i2s_tx(unsigned id)
{
    return id == DDMA_ID_PSC0_TX || id == DDMA_ID_PSC2_TX;
}

static bool ddma_is_i2s_rx(unsigned id)
{
    return id == DDMA_ID_PSC0_RX || id == DDMA_ID_PSC2_RX;
}

static void ddma_update_irq(AuDdma *d)
{
    uint32_t intstat = 0;
    for (int i = 0; i < DDMA_CHANNELS; i++) {
        if (d->ch[i].irq & 1) {
            intstat |= 1u << i;
        }
    }
    gpint_set_input(d->gpint, CHANNEL_DDMA, (intstat & d->inten) != 0);
}

/* Arms the pacing timer for the earliest channel still waiting for its due time. */
static void ddma_arm(AuDdma *d, int64_t now)
{
    int64_t next = INT64_MAX;
    for (int i = 0; i < DDMA_CHANNELS; i++) {
        if (d->ch[i].due > now && d->ch[i].due < next) {
            next = d->ch[i].due;
        }
    }
    if (next != INT64_MAX) {
        timer_mod(d->pace, next);
    }
}

static void ddma_run(AuDdma *d, int index)
{
    DdmaChannel *ch = &d->ch[index];
    uint8_t chunk[4096];
    while (ch->cfg & DDMA_CHANCFG_EN) {
        uint32_t desc[8];
        cpu_physical_memory_read(ch->des_ptr, desc, sizeof(desc));
        for (int i = 0; i < 8; i++) {
            desc[i] = le32_to_cpu(desc[i]);
        }
        uint32_t cmd0 = desc[0];
        if (!(cmd0 & DDMA_DESC_V)) {
            break;
        }
        unsigned sid = DDMA_DESC_SID(cmd0), did = DDMA_DESC_DID(cmd0);
        bool sid_ok = sid == DDMA_ID_ALWAYS_HIGH || sid == DDMA_ID_SD0_RX || ddma_is_i2s_rx(sid);
        bool did_ok = did == DDMA_ID_ALWAYS_HIGH || did == DDMA_ID_SD0_TX || ddma_is_i2s_tx(did);
        if (!sid_ok || !did_ok) {
            if (!(d->unsupported_logged & (1u << index))) {
                d->unsupported_logged |= 1u << index;
                qemu_log_mask(LOG_UNIMP, "medianav: DDMA channel %d device IDs %u -> %u not modelled\n", index,
                              sid, did);
            }
            break;
        }
        uint32_t count = DDMA_DESC_BC(desc[1]);
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        if (!ch->due) {
            bool audio = ddma_is_i2s_rx(sid) || ddma_is_i2s_tx(did);
            ch->due = now + (int64_t)count * (audio ? I2S_NS_PER_BYTE : DDMA_NS_PER_BYTE);
        }
        if (ch->due > now) {
            ddma_arm(d, now);
            break;
        }
        uint32_t left = count - MIN(ch->done, count);
        if (sid == DDMA_ID_SD0_RX) {
            left = MIN(left, sd_rx_avail(d->sd));
        }
        if (did == DDMA_ID_SD0_TX) {
            left = MIN(left, sd_tx_space(d->sd));
        }
        while (left) {
            uint32_t n = MIN(left, sizeof(chunk));
            if (sid == DDMA_ID_SD0_RX) {
                sd_rx_pop(d->sd, chunk, n);
            } else if (ddma_is_i2s_rx(sid)) {
                memset(chunk, 0, n);
            } else {
                cpu_physical_memory_read(desc[2] + ch->done, chunk, n);
            }
            if (did == DDMA_ID_SD0_TX) {
                sd_tx_push(d->sd, chunk, n);
            } else if (ddma_is_i2s_tx(did)) {
                /* dropped: no audio output */
            } else {
                cpu_physical_memory_write(desc[4] + ch->done, chunk, n);
            }
            ch->done += n;
            left -= n;
        }
        ch->bytecnt = count - MIN(ch->done, count);
        if (ch->done < count) {
            break; /* waiting for the device */
        }
        uint32_t cleared = cpu_to_le32(cmd0 & ~DDMA_DESC_V);
        cpu_physical_memory_write(ch->des_ptr, &cleared, sizeof(cleared));
        if (cmd0 & DDMA_DESC_IE) {
            if (ch->irq & 1) {
                /* The driver counts one buffer per interrupt: this one merges with the previous. */
                qemu_log_mask(LOG_GUEST_ERROR,
                              "medianav: DDMA channel %d descriptor done while its interrupt is still pending\n", index);
            }
            ch->irq = 1;
        }
        ch->done = 0;
        ch->due = 0;
        ch->des_ptr = DDMA_DESC_NXT(desc[7]);
    }
    sd_update_irq(d->sd);
    ddma_update_irq(d);
}

static void ddma_kick(AuDdma *d)
{
    for (int i = 0; i < DDMA_CHANNELS; i++) {
        ddma_run(d, i);
    }
}

static void ddma_pace(void *opaque)
{
    ddma_kick(opaque);
}

static uint64_t ddma_read(void *opaque, hwaddr addr, unsigned size)
{
    AuDdma *d = opaque;
    if (addr < DDMA_CHANNELS * DDMA_CH_STRIDE) {
        DdmaChannel *ch = &d->ch[addr / DDMA_CH_STRIDE];
        switch (addr % DDMA_CH_STRIDE) {
        case DDMA_CH_CFG:
            return ch->cfg;
        case DDMA_CH_DES_PTR:
            return ch->des_ptr;
        case DDMA_CH_STAT_PTR:
            return ch->stat_ptr;
        case DDMA_CH_DBELL:
            return 0;
        case DDMA_CH_IRQ:
            return ch->irq;
        case DDMA_CH_STAT:
            return (ch->cfg & DDMA_CHANCFG_EN) ? 0 : DDMA_CHANSTATUS_H;
        case DDMA_CH_BYTECNT:
            return ch->bytecnt;
        }
    } else {
        switch (addr) {
        case DDMA_CONFIG:
            return d->config;
        case DDMA_INTSTAT: {
            uint32_t intstat = 0;
            for (int i = 0; i < DDMA_CHANNELS; i++) {
                intstat |= (d->ch[i].irq & 1) << i;
            }
            return intstat;
        }
        case DDMA_THROTTLE:
            return d->throttle;
        case DDMA_INTEN:
            return d->inten;
        }
    }
    unimp_log("read ", DDMA_BASE + addr, size, 0);
    return 0;
}

static void ddma_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuDdma *d = opaque;
    if (addr < DDMA_CHANNELS * DDMA_CH_STRIDE) {
        int index = addr / DDMA_CH_STRIDE;
        DdmaChannel *ch = &d->ch[index];
        switch (addr % DDMA_CH_STRIDE) {
        case DDMA_CH_CFG:
            if ((ch->cfg & DDMA_CHANCFG_EN) && !(value & DDMA_CHANCFG_EN)) {
                ch->done = 0; /* a stopped channel drops the descriptor in progress */
                ch->due = 0;
            }
            ch->cfg = value;
            break;
        case DDMA_CH_DES_PTR:
            ch->des_ptr = value;
            ch->done = 0;
            ch->due = 0;
            break;
        case DDMA_CH_STAT_PTR:
            ch->stat_ptr = value;
            break;
        case DDMA_CH_DBELL:
        case DDMA_CH_STAT:
            break;
        case DDMA_CH_IRQ:
            ch->irq = value;
            break;
        default:
            unimp_log("write", DDMA_BASE + addr, size, value);
            return;
        }
        ddma_run(d, index);
        return;
    }
    switch (addr) {
    case DDMA_CONFIG:
        d->config = value;
        break;
    case DDMA_THROTTLE:
        d->throttle = value;
        break;
    case DDMA_INTEN:
        d->inten = value;
        break;
    default:
        unimp_log("write", DDMA_BASE + addr, size, value);
        return;
    }
    ddma_update_irq(d);
}

static const MemoryRegionOps ddma_ops = {
    .read = ddma_read,
    .write = ddma_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void ddma_reset(AuDdma *d)
{
    if (d->pace) {
        timer_del(d->pace);
    }
    memset(d->ch, 0, sizeof(d->ch));
    d->config = d->throttle = d->inten = 0;
}

/* Touch panel controller. */

static int touch_raw(int base, int per_x, int per_y, int x, int y)
{
    int raw = base + (per_x * (x - TOUCH_WIDTH / 2) + per_y * (y - TOUCH_HEIGHT / 2)) / 1000;
    return MIN(MAX(raw, 0), TOUCH_RAW_MAX);
}

/* 12-bit value for a select byte; 0xfff, which the driver rejects, while the pen is up. */
static uint16_t touch_value(Touch *t, uint8_t select)
{
    if (!t->down) {
        return 0xfff;
    }
    switch (select >> 1) {
    case TOUCH_SELECT_X:
        return 0xfff - touch_raw(TOUCH_CAL_X0, TOUCH_CAL_XX, TOUCH_CAL_XY, t->x, t->y);
    case TOUCH_SELECT_Y:
        return 0xfff - touch_raw(TOUCH_CAL_Y0, TOUCH_CAL_YX, TOUCH_CAL_YY, t->x, t->y);
    }
    return 0;
}

static void touch_write(Touch *t, const uint8_t *data, unsigned length)
{
    if (length == 1) {
        t->select = data[0];
        t->read_pos = 0;
    } else if (length >= 2) {
        t->regs[data[0]] = data[1];
    }
}

static uint8_t touch_read(Touch *t)
{
    uint16_t value = touch_value(t, t->select);
    unsigned pos = t->read_pos++;
    if (pos == 0) {
        return value >> 4;
    }
    return pos == 1 ? (value & 0xf) << 4 : 0;
}

static void touch_set_pen(Touch *t, bool down)
{
    t->down = down;
    if (down) {
        t->down_since = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    }
    /* The level line first: the driver reads both once the interrupt line has fallen. */
    gpint_set_input(t->gpint, TOUCH_PEN_LEVEL, !down);
    gpint_set_input(t->gpint, TOUCH_PEN_IRQ, !down);
}

static void touch_release(void *opaque)
{
    Touch *t = opaque;
    if (t->down && !t->button) {
        touch_set_pen(t, false);
    }
}

static void touch_event(DeviceState *dev, QemuConsole *src, InputEvent *evt)
{
    Touch *t = &medianav.touch;
    if (evt->type == INPUT_EVENT_KIND_ABS) {
        InputMoveEvent *move = evt->u.abs.data;
        if (move->axis == INPUT_AXIS_X) {
            t->x = qemu_input_scale_axis(move->value, INPUT_EVENT_ABS_MIN, INPUT_EVENT_ABS_MAX, 0, TOUCH_WIDTH - 1);
        } else if (move->axis == INPUT_AXIS_Y) {
            t->y = qemu_input_scale_axis(move->value, INPUT_EVENT_ABS_MIN, INPUT_EVENT_ABS_MAX, 0, TOUCH_HEIGHT - 1);
        }
    } else if (evt->type == INPUT_EVENT_KIND_BTN) {
        InputBtnEvent *btn = evt->u.btn.data;
        if (btn->button == INPUT_BUTTON_LEFT) {
            t->button = btn->down;
        }
    }
}

/* A press puts the pen down at once; a release lifts it no sooner than TOUCH_HOLD_NS after the press. */
static void touch_sync(DeviceState *dev)
{
    Touch *t = &medianav.touch;
    if (t->button) {
        timer_del(t->release);
        if (!t->down) {
            touch_set_pen(t, true);
        }
    } else if (t->down) {
        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        timer_mod(t->release, MAX(t->down_since + TOUCH_HOLD_NS, now));
    }
}

static const QemuInputHandler touch_handler = {
    .name = "MediaNav touch panel",
    .mask = INPUT_EVENT_MASK_BTN | INPUT_EVENT_MASK_ABS,
    .event = touch_event,
    .sync = touch_sync,
};

/* After the GPINT reset: pen up, both lines high. */
static void touch_reset(Touch *t)
{
    timer_del(t->release);
    t->button = false;
    t->select = 0;
    t->read_pos = 0;
    memset(t->regs, 0, sizeof(t->regs));
    touch_set_pen(t, false);
}

/*
 * PSC3 SMBus master. Transmit words queue until PCR.MS; the whole transfer then runs at once: each segment is an
 * address byte (bit 0 set for a read) followed by one word per byte, and ends on a word carrying stop or restart.
 * Read segments put their bytes in the receive FIFO. Completion sets EVNT.MD; an address no device answers sets
 * EVNT.AN. Status: SR while the PSC is enabled, DR while the SMBus is (CFG.DE), and the FIFO empty bits.
 */

static void smb_run(AuSmb *s)
{
    unsigned i = 0;
    while (i < s->tx_count) {
        uint8_t address = s->tx[i] & 0xff;
        bool end = s->tx[i++] & SMB_TXRX_END;
        bool read = address & 1;
        Touch *device = (address >> 1) == TOUCH_I2C_ADDR ? s->touch : NULL;
        if (!device) {
            s->evnt |= SMB_EVNT_AN;
            break;
        }
        uint8_t data[SMB_FIFO];
        unsigned length = 0;
        while (!end && i < s->tx_count) {
            uint32_t word = s->tx[i++];
            end = word & SMB_TXRX_END;
            if (!read) {
                data[length++] = word & 0xff;
            } else if (s->rx_count < SMB_FIFO) {
                s->rx[(s->rx_head + s->rx_count++) % SMB_FIFO] = touch_read(device);
            }
        }
        if (!read) {
            touch_write(device, data, length);
        }
    }
    s->tx_count = 0;
    s->evnt |= SMB_EVNT_MD;
}

static uint64_t smb_read(void *opaque, hwaddr addr, unsigned size)
{
    AuSmb *s = opaque;
    switch (addr) {
    case PSC_SEL:
        return s->sel;
    case PSC_CTL:
        return s->ctl;
    case SMB_CFG:
        return s->cfg;
    case SMB_MSK:
        return s->msk;
    case SMB_PCR:
        return 0;
    case SMB_STS: {
        uint32_t sts = 0;
        if ((s->ctl & PSC_CTL_ENABLE) == PSC_CTL_ENABLE) {
            sts |= SMB_STS_SR;
            if (s->cfg & SMB_CFG_DE) {
                sts |= SMB_STS_DR;
            }
        }
        if (!s->tx_count) {
            sts |= SMB_STS_TE;
        }
        if (!s->rx_count) {
            sts |= SMB_STS_RE;
        }
        return sts;
    }
    case SMB_EVNT:
        return s->evnt;
    case SMB_TXRX: {
        if (!s->rx_count) {
            qemu_log_mask(LOG_GUEST_ERROR, "medianav: SMBus receive FIFO read while empty\n");
            return 0;
        }
        uint8_t byte = s->rx[s->rx_head];
        s->rx_head = (s->rx_head + 1) % SMB_FIFO;
        s->rx_count--;
        return byte;
    }
    case SMB_TMR:
        return s->tmr;
    }
    unimp_log("read ", PSC3_BASE + addr, size, 0);
    return 0;
}

static void smb_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuSmb *s = opaque;
    switch (addr) {
    case PSC_SEL:
        s->sel = value;
        return;
    case PSC_CTL:
        s->ctl = value;
        return;
    case SMB_CFG:
        s->cfg = value;
        return;
    case SMB_MSK:
        s->msk = value;
        return;
    case SMB_PCR:
        if (value & SMB_PCR_DC) {
            s->tx_count = 0;
        }
        if (value & SMB_PCR_RC) {
            s->rx_head = s->rx_count = 0;
        }
        if (value & SMB_PCR_MS) {
            smb_run(s);
        }
        return;
    case SMB_EVNT:
        s->evnt &= ~value;
        return;
    case SMB_TXRX:
        if (s->tx_count < SMB_FIFO) {
            s->tx[s->tx_count++] = value;
        } else {
            qemu_log_mask(LOG_GUEST_ERROR, "medianav: SMBus transmit FIFO overflow\n");
        }
        return;
    case SMB_TMR:
        s->tmr = value;
        return;
    }
    unimp_log("write", PSC3_BASE + addr, size, value);
}

static const MemoryRegionOps smb_ops = {
    .read = smb_read,
    .write = smb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void smb_reset(AuSmb *s)
{
    s->sel = s->ctl = s->cfg = s->msk = s->evnt = s->tmr = 0;
    s->tx_count = s->rx_head = s->rx_count = 0;
}

/* PSC in I2S mode: SR while the PSC is enabled, DR while the I2S unit is too; FIFOs empty, no events. */

static uint64_t i2s_read(void *opaque, hwaddr addr, unsigned size)
{
    AuI2s *s = opaque;
    switch (addr) {
    case PSC_SEL:
        return s->sel;
    case PSC_CTL:
        return s->ctl;
    case I2S_CFG:
        return s->cfg;
    case I2S_MSK:
        return s->msk;
    case I2S_PCR:
    case I2S_EVNT:
    case I2S_TXRX:
        return 0;
    case I2S_UDF:
        return s->udf;
    case I2S_STS: {
        uint32_t sts = I2S_STS_TE | I2S_STS_RE;
        if ((s->ctl & PSC_CTL_ENABLE) == PSC_CTL_ENABLE) {
            sts |= I2S_STS_SR;
            if (s->cfg & I2S_CFG_DE) {
                sts |= I2S_STS_DR;
            }
        }
        return sts;
    }
    }
    unimp_log("read ", s->base + addr, size, 0);
    return 0;
}

static void i2s_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuI2s *s = opaque;
    switch (addr) {
    case PSC_SEL:
        s->sel = value;
        return;
    case PSC_CTL:
        s->ctl = value;
        return;
    case I2S_CFG:
        s->cfg = value;
        return;
    case I2S_MSK:
        s->msk = value;
        return;
    case I2S_UDF:
        s->udf = value;
        return;
    case I2S_PCR:  /* start and stop: the DDMA alone moves the data */
    case I2S_EVNT: /* write one to clear: no event is ever raised */
    case I2S_TXRX: /* dropped, as the DDMA drops the stream */
        return;
    }
    unimp_log("write", s->base + addr, size, value);
}

static const MemoryRegionOps i2s_ops = {
    .read = i2s_read,
    .write = i2s_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void i2s_reset(AuI2s *s)
{
    s->sel = s->ctl = s->cfg = s->msk = s->udf = 0;
}

/* USB setup registers and the interrupt line of the USB controllers. */

static void usb_update_irq(AuUsb *u)
{
    gpint_set_input(u->gpint, CHANNEL_USB, (u->lines & u->regs[USB_INTR_ENABLE / 4]) != 0);
}

/* Interrupt line of a controller; n is its bit in INTR_STATUS. */
static void usb_line(void *opaque, int n, int level)
{
    AuUsb *u = opaque;
    if (level) {
        u->lines |= 1u << n;
    } else {
        u->lines &= ~(1u << n);
    }
    usb_update_irq(u);
}

static SysBusDevice *usb_controller(const char *type, const char *id)
{
    DeviceState *dev = qdev_new(type);
    qdev_set_id(dev, g_strdup(id), &error_fatal);
    return SYS_BUS_DEVICE(dev);
}

static uint64_t usb_read(void *opaque, hwaddr addr, unsigned size)
{
    AuUsb *u = opaque;
    if (addr == USB_INTR_STATUS) {
        return u->lines;
    }
    return u->regs[addr / 4];
}

static void usb_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    AuUsb *u = opaque;
    if (addr == USB_INTR_STATUS) {
        return; /* the status follows the controllers' lines */
    }
    u->regs[addr / 4] = value;
    if (addr == USB_INTR_ENABLE) {
        usb_update_irq(u);
    }
}

static const MemoryRegionOps usb_ops = {
    .read = usb_read,
    .write = usb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void usb_reset(AuUsb *u)
{
    memset(u->regs, 0, sizeof(u->regs));
    usb_update_irq(u);
}

/*
 * Mali-200. The cores come out of a reset at once and keep their registers; RAWSTAT is writable, as the Utgard
 * driver uses it to raise a test interrupt. A job start is logged (-d unimp); the core shows itself active for a
 * fixed guest time (MALI_GP_JOB_NS, MALI_PP_JOB_NS), then goes idle and raises its end-of-job interrupt, as
 * MaliDrv.dll's bottom halves read it. GP: at the end of the job its VS list is run and the vertex shader's outputs
 * written (mali_gp.c), then the PLBU list is run and each triangle added to the polygon lists of the blocks under it
 * (mali_plbu.c); the PP does not run these lists yet, so no polygon is drawn. The job ends when STATUS shows neither
 * the vertex shader nor the PLBU active; the end-of-list bits are those of the units the command started. PP: at the
 * end of the job its render list is walked and every tile written in the clear colour (mali_pp.c), then
 * END_OF_FRAME.
 */

static void mali_update_irq(Mali *m, MaliIrq *irq)
{
    gpint_set_input(m->gpint, irq->channel, (irq->rawstat & irq->mask) != 0);
}

static void mali_irq_reset(Mali *m, MaliIrq *irq)
{
    irq->rawstat = 0;
    irq->mask = 0;
    mali_update_irq(m, irq);
}

static void mali_gp_reset(Mali *m)
{
    timer_del(m->gp_job);
    memset(m->gp, 0, sizeof(m->gp));
    m->gp_status = 0;
    mali_irq_reset(m, &m->gp_irq);
}

static void mali_pp_reset(Mali *m)
{
    timer_del(m->pp_job);
    memset(m->pp, 0, sizeof(m->pp));
    m->pp_status = 0;
    mali_irq_reset(m, &m->pp_irq);
}

static void mali_mmu_reset(Mali *m)
{
    m->mmu_dte = 0;
    m->mmu_fault_addr = 0;
    m->mmu_status = MMU_STATUS_IDLE | MMU_STATUS_REPLAY_EMPTY;
    mali_irq_reset(m, &m->mmu_irq);
}

/* Interrupt registers shared by the three cores; returns false for any other offset. */
static bool mali_irq_read(MaliIrq *irq, hwaddr addr, hwaddr rawstat, hwaddr mask, hwaddr status, uint64_t *value)
{
    if (addr == rawstat) {
        *value = irq->rawstat;
    } else if (addr == mask) {
        *value = irq->mask;
    } else if (addr == status) {
        *value = irq->rawstat & irq->mask;
    } else {
        return false;
    }
    return true;
}

static bool mali_irq_write(Mali *m, MaliIrq *irq, hwaddr addr, hwaddr rawstat, hwaddr clear, hwaddr mask,
                           uint32_t value)
{
    if (addr == rawstat) {
        irq->rawstat |= value;
    } else if (addr == clear) {
        irq->rawstat &= ~value;
    } else if (addr == mask) {
        irq->mask = value;
    } else {
        return false;
    }
    mali_update_irq(m, irq);
    return true;
}

static void put_le32(GByteArray *out, uint32_t value)
{
    uint32_t le = cpu_to_le32(value);
    g_byte_array_append(out, (const guint8 *)&le, sizeof(le));
}

/* Writes the snapshot of a job start described above MALI_DUMP_MAGIC; a no-op without mali-dump. */
static void mali_dump_job(Mali *m, uint32_t core, uint32_t command, const uint32_t *regs, size_t nregs)
{
    if (!m->dump_dir || !*m->dump_dir || m->dump_count >= MALI_DUMP_MAX) {
        return;
    }
    g_autoptr(GByteArray) pages = g_byte_array_new();
    uint32_t count = 0;
    uint32_t dir[MMU_TABLE_ENTRIES];
    uint32_t table[MMU_TABLE_ENTRIES];
    uint8_t page[MMU_PAGE_SIZE];
    cpu_physical_memory_read(m->mmu_dte, dir, sizeof(dir));
    for (unsigned i = 0; i < MMU_TABLE_ENTRIES; i++) {
        uint32_t pde = le32_to_cpu(dir[i]);
        if (!(pde & MMU_ENTRY_PRESENT)) {
            continue;
        }
        cpu_physical_memory_read(pde & MMU_ENTRY_ADDR_MASK, table, sizeof(table));
        for (unsigned j = 0; j < MMU_TABLE_ENTRIES; j++) {
            uint32_t pte = le32_to_cpu(table[j]);
            if (!(pte & MMU_ENTRY_PRESENT)) {
                continue;
            }
            cpu_physical_memory_read(pte & MMU_ENTRY_ADDR_MASK, page, sizeof(page));
            put_le32(pages, (i << 22) | (j << 12));
            put_le32(pages, pte);
            g_byte_array_append(pages, page, sizeof(page));
            count++;
        }
    }
    g_autoptr(GByteArray) out = g_byte_array_new();
    g_byte_array_append(out, (const guint8 *)MALI_DUMP_MAGIC, 8);
    put_le32(out, core);
    put_le32(out, command);
    put_le32(out, m->mmu_dte);
    put_le32(out, nregs);
    put_le32(out, count);
    for (size_t i = 0; i < nregs; i++) {
        put_le32(out, regs[i]);
    }
    g_byte_array_append(out, pages->data, pages->len);
    g_autofree char *path = g_strdup_printf("%s/job-%04u-%s.bin", m->dump_dir, m->dump_count,
                                            core == MALI_DUMP_GP ? "gp" : "pp");
    g_autoptr(GError) error = NULL;
    if (!g_file_set_contents(path, (const char *)out->data, out->len, &error)) {
        error_report("mali-dump: %s", error->message);
        return;
    }
    m->dump_count++;
}

/*
 * Physical address of a Mali virtual address through the MMU's page directory and table; the address itself while
 * paging is off. False for a page that is not present (no page fault is raised: the access is left out).
 */
static bool mali_translate(Mali *m, uint32_t va, hwaddr *pa)
{
    if (!(m->mmu_status & MMU_STATUS_PAGING)) {
        *pa = va;
        return true;
    }
    uint32_t pde = ldl_le_phys(&address_space_memory, m->mmu_dte + (va >> 22) * 4);
    if (!(pde & MMU_ENTRY_PRESENT)) {
        return false;
    }
    uint32_t pte = ldl_le_phys(&address_space_memory, (pde & MMU_ENTRY_ADDR_MASK) + ((va >> 12) & 0x3ff) * 4);
    if (!(pte & MMU_ENTRY_PRESENT)) {
        return false;
    }
    *pa = (pte & MMU_ENTRY_ADDR_MASK) | (va & (MMU_PAGE_SIZE - 1));
    return true;
}

/* Copies between the GPU's view of memory and buf, page by page; false at the first page that is not mapped. */
static bool mali_access(Mali *m, uint32_t va, void *buf, uint32_t len, bool is_write)
{
    uint8_t *p = buf;
    while (len) {
        uint32_t chunk = MIN(len, MMU_PAGE_SIZE - (va & (MMU_PAGE_SIZE - 1)));
        hwaddr pa;
        if (!mali_translate(m, va, &pa)) {
            return false;
        }
        cpu_physical_memory_rw(pa, p, chunk, is_write);
        va += chunk;
        p += chunk;
        len -= chunk;
    }
    return true;
}

static bool mali_mem_read(void *opaque, uint32_t va, void *buf, uint32_t len)
{
    return mali_access(opaque, va, buf, len, false);
}

static bool mali_mem_write(void *opaque, uint32_t va, const void *buf, uint32_t len)
{
    return mali_access(opaque, va, (void *)buf, len, true);
}

static void mali_pp_mem_log(void *opaque, const char *line)
{
    qemu_log_mask(LOG_UNIMP, "medianav: mali pp %s\n", line);
}

static void mali_gp_mem_log(void *opaque, const char *line)
{
    qemu_log_mask(LOG_UNIMP, "medianav: mali gp %s\n", line);
}

QEMU_BUILD_BUG_ON(MALI_PP_REGS > PP_BANK_SIZE / 4);
QEMU_BUILD_BUG_ON(MALI_GP_REGS > GP_BANK_SIZE / 4);
QEMU_BUILD_BUG_ON(MALI_GP_VSCL_START != GP_VSCL_START || MALI_GP_VSCL_END != GP_VSCL_END);
QEMU_BUILD_BUG_ON(MALI_PLBU_REGS > GP_BANK_SIZE / 4);
QEMU_BUILD_BUG_ON(MALI_PLBU_CL_START != GP_PLBUCL_START || MALI_PLBU_CL_END != GP_PLBUCL_END);

/* End of a PP job: its frame is written (mali_pp.c), then END_OF_FRAME. */
static void mali_pp_job_done(void *opaque)
{
    Mali *m = opaque;
    const MaliMemory mem = {m, mali_mem_read, mali_mem_write, mali_pp_mem_log};
    mali_pp_run(m->pp, &mem);
    m->pp_status &= ~PP_STATUS_RENDERING_ACTIVE;
    m->pp_irq.rawstat |= PP_IRQ_END_OF_FRAME;
    mali_update_irq(m, &m->pp_irq);
}

/* End of a GP job: the VS list (mali_gp.c), then the PLBU list (mali_plbu.c), each if the command started it, then
 * the end-of-list interrupts. The PLBU reads the positions that the vertex shader has just written. */
static void mali_gp_job_done(void *opaque)
{
    Mali *m = opaque;
    const MaliMemory mem = {m, mali_mem_read, mali_mem_write, mali_gp_mem_log};
    uint32_t ended = 0;
    if (m->gp_status & GP_STATUS_VS_ACTIVE) {
        mali_gp_run_vs(m->gp, &mem);
        ended |= GP_IRQ_VS_END_CMD_LST;
    }
    if (m->gp_status & GP_STATUS_PLBU_ACTIVE) {
        mali_plbu_run(m->gp, &mem);
        ended |= GP_IRQ_PLBU_END_CMD_LST;
    }
    m->gp_status &= ~(GP_STATUS_VS_ACTIVE | GP_STATUS_PLBU_ACTIVE);
    m->gp_irq.rawstat |= ended;
    mali_update_irq(m, &m->gp_irq);
}

static uint64_t mali_gp_read(void *opaque, hwaddr addr, unsigned size)
{
    Mali *m = opaque;
    uint64_t value;
    if (mali_irq_read(&m->gp_irq, addr, GP_INT_RAWSTAT, GP_INT_MASK, GP_INT_STAT, &value)) {
        return value;
    }
    switch (addr) {
    case GP_VERSION:
        return MALI_GP_VERSION;
    case GP_STATUS:
        return m->gp_status;
    }
    if (addr < GP_BANK_SIZE && !(addr & 3)) {
        return m->gp[addr / 4];
    }
    unimp_log("read ", MALI_GP_BASE + addr, size, 0);
    return 0;
}

static void mali_gp_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    Mali *m = opaque;
    if (mali_irq_write(m, &m->gp_irq, addr, GP_INT_RAWSTAT, GP_INT_CLEAR, GP_INT_MASK, value)) {
        return;
    }
    if (addr == GP_CMD) {
        if (value & GP_CMD_RESET) {
            mali_gp_reset(m);
        }
        if (value & GP_CMD_STOP_BUS) {
            m->gp_status |= GP_STATUS_BUS_STOPPED;
        }
        if (value & (GP_CMD_START_VS | GP_CMD_START_PLBU)) {
            qemu_log_mask(LOG_UNIMP,
                          "medianav: mali gp start 0x%" PRIx64 " vs 0x%08x-0x%08x plbu 0x%08x-0x%08x\n",
                          value, m->gp[GP_VSCL_START / 4], m->gp[GP_VSCL_END / 4], m->gp[GP_PLBUCL_START / 4],
                          m->gp[GP_PLBUCL_END / 4]);
            mali_dump_job(m, MALI_DUMP_GP, value, m->gp, ARRAY_SIZE(m->gp));
            if (value & GP_CMD_START_VS) {
                m->gp_status |= GP_STATUS_VS_ACTIVE;
            }
            if (value & GP_CMD_START_PLBU) {
                m->gp_status |= GP_STATUS_PLBU_ACTIVE;
            }
            timer_mod(m->gp_job, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + MALI_GP_JOB_NS);
        }
        return;
    }
    if (addr < GP_BANK_SIZE && !(addr & 3) && addr != GP_VERSION && addr != GP_STATUS) {
        m->gp[addr / 4] = value;
        return;
    }
    unimp_log("write", MALI_GP_BASE + addr, size, value);
}

static uint64_t mali_pp_read(void *opaque, hwaddr addr, unsigned size)
{
    Mali *m = opaque;
    uint64_t value;
    if (mali_irq_read(&m->pp_irq, addr, PP_INT_RAWSTAT, PP_INT_MASK, PP_INT_STATUS, &value)) {
        return value;
    }
    switch (addr) {
    case PP_VERSION:
        return MALI_PP_VERSION;
    case PP_STATUS:
        return m->pp_status;
    }
    if (addr < PP_BANK_SIZE && !(addr & 3)) {
        return m->pp[addr / 4];
    }
    unimp_log("read ", MALI_PP_BASE + addr, size, 0);
    return 0;
}

static void mali_pp_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    Mali *m = opaque;
    if (mali_irq_write(m, &m->pp_irq, addr, PP_INT_RAWSTAT, PP_INT_CLEAR, PP_INT_MASK, value)) {
        return;
    }
    if (addr == PP_CTRL_MGMT) {
        if (value & PP_CTRL_FORCE_RESET) {
            mali_pp_reset(m);
        }
        if (value & PP_CTRL_STOP_BUS) {
            m->pp_status |= PP_STATUS_BUS_STOPPED;
        }
        if (value & PP_CTRL_START_RENDERING) {
            qemu_log_mask(LOG_UNIMP, "medianav: mali pp start frame 0x%08x rsw 0x%08x\n",
                          m->pp[PP_FRAME / 4], m->pp[PP_RSW / 4]);
            mali_dump_job(m, MALI_DUMP_PP, value, m->pp, ARRAY_SIZE(m->pp));
            m->pp_status |= PP_STATUS_RENDERING_ACTIVE;
            timer_mod(m->pp_job, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + MALI_PP_JOB_NS);
        }
        return;
    }
    if (addr < PP_BANK_SIZE && !(addr & 3) && addr != PP_VERSION && addr != PP_STATUS) {
        m->pp[addr / 4] = value;
        return;
    }
    unimp_log("write", MALI_PP_BASE + addr, size, value);
}

static uint64_t mali_mmu_read(void *opaque, hwaddr addr, unsigned size)
{
    Mali *m = opaque;
    uint64_t value;
    if (mali_irq_read(&m->mmu_irq, addr, MMU_INT_RAWSTAT, MMU_INT_MASK, MMU_INT_STATUS, &value)) {
        return value;
    }
    switch (addr) {
    case MMU_DTE_ADDR:
        return m->mmu_dte;
    case MMU_STATUS:
        return m->mmu_status;
    case MMU_PAGE_FAULT_ADDR:
        return m->mmu_fault_addr;
    }
    unimp_log("read ", MALI_MMU_BASE + addr, size, 0);
    return 0;
}

static void mali_mmu_write(void *opaque, hwaddr addr, uint64_t value, unsigned size)
{
    Mali *m = opaque;
    if (mali_irq_write(m, &m->mmu_irq, addr, MMU_INT_RAWSTAT, MMU_INT_CLEAR, MMU_INT_MASK, value)) {
        return;
    }
    switch (addr) {
    case MMU_DTE_ADDR:
        m->mmu_dte = value & ~0xfffu;
        return;
    case MMU_ZAP_ONE_LINE:
        return;
    case MMU_COMMAND:
        switch (value) {
        case MMU_CMD_ENABLE_PAGING:
            m->mmu_status |= MMU_STATUS_PAGING;
            break;
        case MMU_CMD_DISABLE_PAGING:
            m->mmu_status &= ~(MMU_STATUS_PAGING | MMU_STATUS_STALL);
            break;
        case MMU_CMD_ENABLE_STALL:
            /* Without paging the MMU is stalled implicitly and the bit stays clear. */
            if (m->mmu_status & MMU_STATUS_PAGING) {
                m->mmu_status |= MMU_STATUS_STALL;
            }
            break;
        case MMU_CMD_DISABLE_STALL:
            m->mmu_status &= ~MMU_STATUS_STALL;
            break;
        case MMU_CMD_ZAP_CACHE:
            break;
        case MMU_CMD_PAGE_FAULT_DONE:
            m->mmu_status &= ~MMU_STATUS_PAGE_FAULT;
            break;
        case MMU_CMD_HARD_RESET:
            mali_mmu_reset(m);
            break;
        default:
            unimp_log("write", MALI_MMU_BASE + addr, size, value);
        }
        return;
    }
    unimp_log("write", MALI_MMU_BASE + addr, size, value);
}

static const MemoryRegionOps mali_pp_ops = {
    .read = mali_pp_read,
    .write = mali_pp_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static const MemoryRegionOps mali_gp_ops = {
    .read = mali_gp_read,
    .write = mali_gp_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static const MemoryRegionOps mali_mmu_ops = {
    .read = mali_mmu_read,
    .write = mali_mmu_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = {.min_access_size = 4, .max_access_size = 4},
};

static void mali_reset(Mali *m)
{
    if (!m->enabled) {
        return;
    }
    mali_pp_reset(m);
    mali_gp_reset(m);
    mali_mmu_reset(m);
}

static void mali_init(Mali *m, AuGpint *gpint, MemoryRegion *sysmem)
{
    m->gpint = gpint;
    m->pp_irq.channel = CHANNEL_MALI_PP;
    m->gp_irq.channel = CHANNEL_MALI_GP;
    m->mmu_irq.channel = CHANNEL_MALI_MMU;
    m->gp_job = timer_new_ns(QEMU_CLOCK_VIRTUAL, mali_gp_job_done, m);
    m->pp_job = timer_new_ns(QEMU_CLOCK_VIRTUAL, mali_pp_job_done, m);
    memory_region_init_io(&m->pp_mmio, NULL, &mali_pp_ops, m, "au1300.mali-pp", MALI_PP_SIZE);
    memory_region_add_subregion(sysmem, MALI_PP_BASE, &m->pp_mmio);
    memory_region_init_io(&m->gp_mmio, NULL, &mali_gp_ops, m, "au1300.mali-gp", MALI_CORE_SIZE);
    memory_region_add_subregion(sysmem, MALI_GP_BASE, &m->gp_mmio);
    memory_region_init_io(&m->mmu_mmio, NULL, &mali_mmu_ops, m, "au1300.mali-mmu", MALI_CORE_SIZE);
    memory_region_add_subregion(sysmem, MALI_MMU_BASE, &m->mmu_mmio);
    memory_region_init_ram(&m->mem, NULL, "medianav.mali-mem", MALI_MEM_SIZE, &error_fatal);
    memory_region_add_subregion(sysmem, MALI_MEM_BASE, &m->mem);
}

static bool mali_get_enabled(Object *obj, Error **errp)
{
    return medianav.mali.enabled;
}

static void mali_set_enabled(Object *obj, bool value, Error **errp)
{
    medianav.mali.enabled = value;
}

static char *mali_get_dump(Object *obj, Error **errp)
{
    return g_strdup(medianav.mali.dump_dir ? medianav.mali.dump_dir : "");
}

static void mali_set_dump(Object *obj, const char *value, Error **errp)
{
    g_free(medianav.mali.dump_dir);
    medianav.mali.dump_dir = g_strdup(value);
}

static void medianav_reset(void *opaque)
{
    MediaNavState *s = opaque;
    cpu_reset(CPU(s->cpu));
    sys_reset(&s->sys);
    lcd_reset(&s->lcd);
    sd_reset(&s->sd0);
    ddma_reset(&s->ddma);
    for (int i = 0; i < UART_COUNT; i++) {
        uart_reset(&s->uart[i]);
    }
    micom_reset(&s->micom);
    AuGpint *g = &s->gpint;
    memset(g->pin_val, 0, sizeof(g->pin_val));
    memset(g->pend, 0, sizeof(g->pend));
    memset(g->mask, 0, sizeof(g->mask));
    memset(g->dev_sel, 0, sizeof(g->dev_sel));
    memset(g->cfg, 0, sizeof(g->cfg));
    memset(g->input, 0, sizeof(g->input));
    g->dma_sel = 0;
    smb_reset(&s->smb);
    for (size_t i = 0; i < ARRAY_SIZE(s->i2s); i++) {
        i2s_reset(&s->i2s[i]);
    }
    usb_reset(&s->usb);
    touch_reset(&s->touch);
    mali_reset(&s->mali);
}

static void medianav_init(MachineState *machine)
{
    MediaNavState *s = &medianav;
    MemoryRegion *sysmem = get_system_memory();

    if (machine->ram_size != RAM_SIZE) {
        error_report("the MediaNav kernel expects %" PRIu64 " MiB of RAM", (uint64_t)(RAM_SIZE / MiB));
        exit(1);
    }
    if (!machine->kernel_filename) {
        error_report("give the unfolded kernel image with -kernel");
        exit(1);
    }

    Clock *cpuclk = clock_new(OBJECT(machine), "cpu-refclk");
    clock_set_hz(cpuclk, CPU_HZ);
    s->cpu = mips_cpu_create_with_clock(machine->cpu_type, cpuclk);
    /* cpu_reset() takes PRId and Config1 from the model, so the model is replaced by an adjusted copy. */
    CPUMIPSState *env = &s->cpu->env;
    mips_def_t *model = g_memdup2(env->cpu_model, sizeof(*model));
    model->CP0_PRid = AU1300_PRID;
    model->CP0_Config1 = (model->CP0_Config1 & ~(63u << CP0C1_MMU)) | ((AU1300_TLB_ENTRIES - 1u) << CP0C1_MMU);
    env->cpu_model = model;
    env->tlb->nb_tlb = AU1300_TLB_ENTRIES;
    cpu_mips_irq_init_cpu(s->cpu);
    cpu_mips_clock_init(s->cpu);

    memory_region_add_subregion(sysmem, 0, machine->ram);
    memory_region_init_ram(&s->pool, NULL, "medianav.pool", POOL_SIZE, &error_fatal);
    memory_region_add_subregion(sysmem, POOL_BASE, &s->pool);

    if (load_image_targphys(machine->kernel_filename, KERNEL_PHYS, RAM_SIZE - KERNEL_PHYS) < 0) {
        error_report("cannot load %s", machine->kernel_filename);
        exit(1);
    }

    /* Reset vector: jump to the kernel entry (lui t0; ori t0; jr t0; nop). */
    const uint32_t stub[] = {
        0x3c080000 | (KERNEL_ENTRY >> 16),
        0x35080000 | (KERNEL_ENTRY & 0xffff),
        0x01000008,
        0x00000000,
    };
    uint32_t stub_le[ARRAY_SIZE(stub)];
    for (size_t i = 0; i < ARRAY_SIZE(stub); i++) {
        stub_le[i] = cpu_to_le32(stub[i]);
    }
    memory_region_init_rom(&s->boot, NULL, "au1300.boot", BOOT_SIZE, &error_fatal);
    memory_region_add_subregion(sysmem, BOOT_PHYS, &s->boot);
    rom_add_blob_fixed("au1300.boot-stub", stub_le, sizeof(stub_le), BOOT_PHYS);

    s->unimp_seen = g_hash_table_new_full(g_int64_hash, g_int64_equal, g_free, NULL);
    memory_region_init_io(&s->soc, NULL, &soc_ops, s, "au1300.unimplemented", SOC_SIZE);
    memory_region_add_subregion_overlap(sysmem, SOC_BASE, &s->soc, -1000);

    for (int i = 0; i < UART_COUNT; i++) {
        uart_init(&s->uart[i], i, &s->gpint, sysmem);
    }
    if (s->micom.table && *s->micom.table) {
        if (!s->micom.enabled) {
            error_report("micom-table needs micom=on");
            exit(1);
        }
        micom_load(&s->micom, s->micom.table);
    }
    if (s->micom.enabled) {
        s->micom.uart = &s->uart[MICOM_UART];
        s->micom.timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, micom_send, &s->micom);
        s->uart[MICOM_UART].micom = &s->micom;
    }

    for (int i = 0; i < 4; i++) {
        s->gpint.cpu_irq[i] = s->cpu->env.irq[GPINT_CPU_IRQ_BASE + i];
    }
    memory_region_init_io(&s->gpint.mmio, NULL, &gpint_ops, &s->gpint, "au1300.gpint", GPINT_SIZE);
    memory_region_add_subregion(sysmem, GPINT_BASE, &s->gpint.mmio);

    s->sys.gpint = &s->gpint;
    s->sys.timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sys_tick, &s->sys);
    memory_region_init_io(&s->sys.mmio, NULL, &sys_ops, &s->sys, "au1300.sys", SYS_SIZE);
    memory_region_add_subregion(sysmem, SYS_BASE, &s->sys.mmio);

    s->lcd.gpint = &s->gpint;
    s->lcd.frame = timer_new_ns(QEMU_CLOCK_VIRTUAL, lcd_frame, &s->lcd);
    s->lcd.con = graphic_console_init(NULL, 0, &lcd_gfx_ops, &s->lcd);
    memory_region_init_io(&s->lcd.mmio, NULL, &lcd_ops, &s->lcd, "au1300.lcd", LCD_SIZE);
    memory_region_add_subregion(sysmem, LCD_BASE, &s->lcd.mmio);

    s->ddma.gpint = &s->gpint;
    s->ddma.sd = &s->sd0;
    s->ddma.pace = timer_new_ns(QEMU_CLOCK_VIRTUAL, ddma_pace, &s->ddma);
    memory_region_init_io(&s->ddma.mmio, NULL, &ddma_ops, &s->ddma, "au1300.ddma", DDMA_SIZE);
    memory_region_add_subregion(sysmem, DDMA_BASE, &s->ddma.mmio);

    s->sd0.gpint = &s->gpint;
    s->sd0.ddma = &s->ddma;
    s->sd0.cmd_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, sd_cmd_done, &s->sd0);
    BlockBackend *emmc = blk_by_name("emmc");
    if (emmc) {
        Emmc *card = &s->sd0.card;
        card->blk = emmc;
        blk_set_perm(card->blk, BLK_PERM_CONSISTENT_READ | BLK_PERM_WRITE, BLK_PERM_ALL, &error_fatal);
        int64_t length = blk_getlength(card->blk);
        if (length < 512 || length % 512) {
            error_report("the eMMC image must be a whole number of 512-byte sectors");
            exit(1);
        }
        card->sectors = length / 512;
    }
    memory_region_init_io(&s->sd0.mmio, NULL, &sd_ops, &s->sd0, "au1300.sd0", SD_SIZE);
    memory_region_add_subregion(sysmem, SD0_BASE, &s->sd0.mmio);

    s->touch.gpint = &s->gpint;
    s->touch.release = timer_new_ns(QEMU_CLOCK_VIRTUAL, touch_release, &s->touch);
    s->touch.input = qemu_input_handler_register(NULL, &touch_handler);
    qemu_input_handler_activate(s->touch.input);
    s->smb.touch = &s->touch;
    memory_region_init_io(&s->smb.mmio, NULL, &smb_ops, &s->smb, "au1300.psc3-smbus", PSC_SIZE);
    memory_region_add_subregion(sysmem, PSC3_BASE, &s->smb.mmio);

    const hwaddr i2s_base[ARRAY_SIZE(s->i2s)] = {PSC0_BASE, PSC2_BASE};
    for (size_t i = 0; i < ARRAY_SIZE(s->i2s); i++) {
        s->i2s[i].base = i2s_base[i];
        memory_region_init_io(&s->i2s[i].mmio, NULL, &i2s_ops, &s->i2s[i], "au1300.psc-i2s", PSC_SIZE);
        memory_region_add_subregion(sysmem, i2s_base[i], &s->i2s[i].mmio);
    }

    s->usb.gpint = &s->gpint;
    memory_region_init_io(&s->usb.mmio, NULL, &usb_ops, &s->usb, "au1300.usb", USB_CTL_SIZE);
    memory_region_add_subregion(sysmem, USB_CTL_BASE, &s->usb.mmio);
    SysBusDevice *ehci = usb_controller("platform-ehci-usb", "ehci");
    sysbus_realize_and_unref(ehci, &error_fatal);
    memory_region_init_alias(&s->usb.ehci_window, NULL, "au1300.ehci", sysbus_mmio_get_region(ehci, 0), 0,
                             USB_EHCI_SIZE);
    memory_region_add_subregion(sysmem, USB_EHCI_BASE, &s->usb.ehci_window);
    sysbus_connect_irq(ehci, 0, qemu_allocate_irq(usb_line, &s->usb, USB_INTR_EHCI_BIT));
    SysBusDevice *ohci = usb_controller("sysbus-ohci", "ohci");
    sysbus_realize_and_unref(ohci, &error_fatal);
    sysbus_mmio_map(ohci, 0, USB_OHCI1_BASE);
    sysbus_connect_irq(ohci, 0, qemu_allocate_irq(usb_line, &s->usb, USB_INTR_OHCI1_BIT));

    if (s->mali.dump_dir && *s->mali.dump_dir && !s->mali.enabled) {
        error_report("mali-dump needs mali=on");
        exit(1);
    }
    if (s->mali.enabled) {
        mali_init(&s->mali, &s->gpint, sysmem);
    }

    qemu_register_reset(medianav_reset, s);
}

static void medianav_machine_init(MachineClass *mc)
{
    mc->desc = "Renault/Dacia MediaNav (Alchemy Au1300, Windows CE 6)";
    mc->init = medianav_init;
    mc->default_cpu_type = MIPS_CPU_TYPE_NAME("24Kf");
    mc->default_ram_size = RAM_SIZE;
    mc->default_ram_id = "medianav.ram";

    ObjectClass *oc = OBJECT_CLASS(mc);
    object_class_property_add_bool(oc, "micom", micom_get_enabled, micom_set_enabled);
    object_class_property_set_description(oc, "micom", "Answer MicomManager on UART1 in place of the MICOM");
    object_class_property_add_str(oc, "micom-table", micom_get_table, micom_set_table);
    object_class_property_set_description(oc, "micom-table", "Items and boot flags of the MICOM (needs micom=on)");
    object_class_property_add_bool(oc, "mali", mali_get_enabled, mali_set_enabled);
    object_class_property_set_description(oc, "mali", "Mali-200 GPU registers and graphics memory");
    object_class_property_add_str(oc, "mali-dump", mali_get_dump, mali_set_dump);
    object_class_property_set_description(oc, "mali-dump",
                                          "Directory for a snapshot of each GPU job start (needs mali=on)");
}

DEFINE_MACHINE("medianav", medianav_machine_init)
