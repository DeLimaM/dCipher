/* Ce qui change d'une carte à l'autre, choisi à la compilation (Kconfig DCIPHER_BOARD, `BOARD=wican ./idf.sh`).
 *
 * - Waveshare ESP32-S3-RS485-CAN : TWAI TX/RX = GPIO15/16, transceiver TJA1051 toujours actif, LED verte sur GPIO17.
 * - MeatPi WiCAN Pro (schéma v1.51, page 3/3, et hw_config.h de wican-fw v4.52p, lus le 10/11/2026) :
 *   TWAI TX/RX = GPIO2/1, transceiver TJA1044 dont STB (GPIO38) le met en veille, puce OBD sur le même bus
 *   tenue en reset (GPIO41), USB-C aiguillé par un PI3USB102E (GPIO11), LED RGB derrière un AW2023 en I2C.
 *
 * Le reste du firmware ne connaît que ces fonctions.
 */
#pragma once

#include <stdbool.h>

#include "driver/gpio.h"
#include "sdkconfig.h"

#if CONFIG_DCIPHER_BOARD_WICAN_PRO
#define BOARD_NAME "wican-pro"
#define BOARD_FW_SUFFIX "-wican"
#define BOARD_CAN_TX GPIO_NUM_2
#define BOARD_CAN_RX GPIO_NUM_1
#else
#define BOARD_NAME "waveshare"
#define BOARD_FW_SUFFIX ""
#define BOARD_CAN_TX GPIO_NUM_15
#define BOARD_CAN_RX GPIO_NUM_16
#endif

/* Tout premier appel d'app_main : TX au récessif, transceiver en veille, puce OBD en reset, USB vers l'ESP32. */
void board_early_init(void);
/* GPIO TX du TWAI repris en GPIO simple au niveau haut (récessif) : démarrage, écoute seule, après fermeture. */
void board_can_tx_recessive(void);
/* Transceiver actif (true) ou en veille, sans effet sur la ligne (false). Sans broche de veille : rien à faire. */
void board_transceiver(bool active);
void board_led_init(void);
void board_led(bool on);
