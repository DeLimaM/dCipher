/* Ce qui change d'une carte à l'autre, choisi à la compilation (Kconfig DCIPHER_BOARD, `BOARD=wican ./idf.sh`).
 *
 * - Waveshare ESP32-S3-RS485-CAN : TWAI TX/RX = GPIO15/16, transceiver TJA1051 toujours actif, LED verte sur GPIO17.
 * - MeatPi WiCAN Pro (schéma v1.51, page 3/3, et hw_config.h de wican-fw v4.52p) :
 *   TWAI TX/RX = GPIO2/1, transceiver TJA1044 dont STB (GPIO38) le met en veille, puce OBD sur le même bus
 *   tenue en reset (GPIO41), USB-C aiguillé par un PI3USB102E (GPIO11), LED RGB derrière un AW2023 en I2C.
 *
 * Le reste du firmware ne connaît que ces fonctions.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "driver/gpio.h"
#include "sdkconfig.h"

#if CONFIG_DCIPHER_BOARD_WICAN_PRO
#define BOARD_HAS_SLEEP 1 /* mesure de la batterie et veille (sleep_mode.c) */
#define BOARD_LED_RGB true /* LED RGB : couleurs de tn_led_rgb */
#define BOARD_NAME "wican-pro"
#define BOARD_FW_SUFFIX "-wican"
#define BOARD_CAN_TX GPIO_NUM_2
#define BOARD_CAN_RX GPIO_NUM_1
/* Lecteur microSD en SDMMC 4 bits (hw_config.h de wican-fw v4.52p) : archive du bus entier (archive_sd.c). */
#define BOARD_HAS_SD 1
#define BOARD_SD_CLK GPIO_NUM_21
#define BOARD_SD_CMD GPIO_NUM_47
#define BOARD_SD_D0 GPIO_NUM_14
#define BOARD_SD_D1 GPIO_NUM_13
#define BOARD_SD_D2 GPIO_NUM_12
#define BOARD_SD_D3 GPIO_NUM_48
#define BOARD_SD_DETECT GPIO_NUM_40
#else
#define BOARD_HAS_SLEEP 0 /* ni mesure de tension, ni moyen de couper son alimentation (autonome.md) */
#define BOARD_LED_RGB false /* une LED verte : motifs réseau seulement */
#define BOARD_NAME "waveshare"
#define BOARD_FW_SUFFIX ""
#define BOARD_CAN_TX GPIO_NUM_15
#define BOARD_CAN_RX GPIO_NUM_16
#define BOARD_HAS_SD 0
#endif

/* Tout premier appel d'app_main : TX au récessif, transceiver en veille, puce OBD en reset, USB vers l'ESP32. */
void board_early_init(void);
/* GPIO TX du TWAI repris en GPIO simple au niveau haut (récessif) : démarrage, écoute seule, après fermeture. */
void board_can_tx_recessive(void);
/* Transceiver actif (true) ou en veille, sans effet sur la ligne (false). Sans broche de veille : rien à faire. */
void board_transceiver(bool active);
void board_led_init(void);
/* Niveaux de 0 à 255. LED d'une seule couleur : allumée dès qu'un niveau n'est pas nul. */
void board_led_rgb(uint8_t r, uint8_t g, uint8_t b);

/* Veille, WiCAN Pro seulement (BOARD_HAS_SLEEP), d'après wican-fw v4.52p. */
/* Tension batterie arrondie au dixième (ts_battery_mv), false si la mesure échoue. */
bool board_battery_mv(uint32_t *mv);
/* Puce OBD endormie comme wican-fw : impulsion de reset, STSLEEP0 sur l'UART1, POWER DOWN à 0, broches tenues. Rend
 * le délai de son endormissement après STSLEEP0, en ms ; -1 si elle ne s'endort pas (pas de « OK », broche d'état
 * restée à 0) : elle est alors remise en reset. */
int board_obd_chip_sleep(void);
/* Puce OBD endormie : broche d'état à 1 (0 : en marche, ou tenue en reset). */
bool board_obd_chip_asleep(void);
/* Réponse à STSLEEP0 du dernier board_obd_chip_sleep, rendue lisible. */
void board_obd_chip_last(char *rsp, size_t size);
/* Puce OBD remise en reset (NRST à 0) : repli quand elle ne s'endort pas. */
void board_obd_chip_reset(void);
/* XO, diagnostic, rien sur le bus CAN : broche d'état à la sortie du reset, bannière, réponses à ATI, VTVERS et STSLCS
 * (réglages de veille de la puce) à 2 Mbit/s, puis la séquence de veille carte éveillée (endormissement, état 5 s
 * après, ATI sans réponse attendue, second endormissement) et retour en reset. Une dizaine de secondes. */
size_t board_obd_chip_probe(char *out, size_t size);
