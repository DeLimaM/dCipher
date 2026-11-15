/* What changes from one board to the other, chosen at build time (Kconfig DCIPHER_BOARD, `BOARD=wican ./idf.sh`).
 *
 * - Waveshare ESP32-S3-RS485-CAN: TWAI TX/RX = GPIO15/16, TJA1051 transceiver always active, green LED on GPIO17.
 * - MeatPi WiCAN Pro (schematic v1.51, page 3/3, and wican-fw v4.52p hw_config.h):
 *   TWAI TX/RX = GPIO2/1, TJA1044 transceiver put in standby by STB (GPIO38), OBD chip on the same bus
 *   held in reset (GPIO41), USB-C routed by a PI3USB102E (GPIO11), RGB LED behind an AW2023 on I2C.
 *
 * The rest of the firmware only knows these functions.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "driver/gpio.h"
#include "sdkconfig.h"

#if CONFIG_DCIPHER_BOARD_WICAN_PRO
#define BOARD_HAS_SLEEP 1 /* battery measurement and sleep (sleep_mode.c) */
#define BOARD_LED_RGB true /* RGB LED: tn_led_rgb colours */
#define BOARD_NAME "wican-pro"
#define BOARD_FW_SUFFIX "-wican"
#define BOARD_CAN_TX GPIO_NUM_2
#define BOARD_CAN_RX GPIO_NUM_1
/* 4-bit SDMMC microSD reader (wican-fw v4.52p hw_config.h): whole-bus archive (archive.c). */
#define BOARD_HAS_SD 1
#define BOARD_SD_CLK GPIO_NUM_21
#define BOARD_SD_CMD GPIO_NUM_47
#define BOARD_SD_D0 GPIO_NUM_14
#define BOARD_SD_D1 GPIO_NUM_13
#define BOARD_SD_D2 GPIO_NUM_12
#define BOARD_SD_D3 GPIO_NUM_48
#define BOARD_SD_DETECT GPIO_NUM_40
#else
#define BOARD_HAS_SLEEP 0 /* neither voltage measurement nor a way to cut its power (standalone.md) */
#define BOARD_LED_RGB false /* one green LED: network patterns only */
#define BOARD_NAME "waveshare"
#define BOARD_FW_SUFFIX ""
#define BOARD_CAN_TX GPIO_NUM_15
#define BOARD_CAN_RX GPIO_NUM_16
#define BOARD_HAS_SD 0
#endif

/* Very first call in app_main: TX recessive, transceiver in standby, OBD chip in reset, USB to the ESP32. */
void board_early_init(void);
/* TWAI TX GPIO taken back as a plain GPIO driven high (recessive): boot, listen-only, after closing. */
void board_can_tx_recessive(void);
/* Transceiver active (true) or in standby, with no effect on the line (false). Without a standby pin: nothing to do. */
void board_transceiver(bool active);
void board_led_init(void);
/* Levels from 0 to 255. Single-colour LED: on as soon as one level is not zero. */
void board_led_rgb(uint8_t r, uint8_t g, uint8_t b);

/* Sleep, WiCAN Pro only (BOARD_HAS_SLEEP), after wican-fw v4.52p. */
/* Battery voltage rounded to a tenth (ts_battery_mv), false if the measurement fails. */
bool board_battery_mv(uint32_t *mv);
/* OBD chip put to sleep as in wican-fw: reset pulse, STSLEEP0 on UART1, POWER DOWN at 0, pins held. Returns the time
 * it took to fall asleep after STSLEEP0, in ms; -1 if it does not fall asleep (no "OK", state pin stayed at 0): it is
 * then put back in reset. */
int board_obd_chip_sleep(void);
/* OBD chip asleep: state pin at 1 (0: running, or held in reset). */
bool board_obd_chip_asleep(void);
/* Answer to STSLEEP0 from the last board_obd_chip_sleep, made printable. */
void board_obd_chip_last(char *rsp, size_t size);
/* OBD chip put back in reset (NRST at 0): fallback when it does not fall asleep. */
void board_obd_chip_reset(void);
/* XO, diagnostics, nothing on the CAN bus: state pin when leaving reset, banner, answers to ATI, VTVERS and STSLCS
 * (chip sleep settings) at 2 Mbit/s, then the sleep sequence with the board awake (falling asleep, state 5 s later,
 * ATI with no answer expected, second sleep request) and back to reset. About ten seconds. */
size_t board_obd_chip_probe(char *out, size_t size);
