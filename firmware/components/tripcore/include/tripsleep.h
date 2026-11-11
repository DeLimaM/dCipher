/*
 * Veille du WiCAN Pro, en C pur (testé sur l'hôte). Machine d'états de light_sleep_task, sleep_mode.c de wican-fw
 * v4.52p (© 2022 Meatpi Electronics, GPL-3.0 ou ultérieure), avec ses réglages d'usine : sous 13,1 V pendant 5 min,
 * la carte s'endort ; au-dessus de 13,2 V pendant 1 s, elle redémarre. Écart voulu : un ordinateur branché sur l'USB
 * empêche la veille (session au laptop, contact mis et moteur coupé). Pas de réveil périodique (désactivé en usine).
 *
 * Seuils vérifiés sur la Sandero (sessions du 07 au 09/11, PID 0x42) : moteur tournant, jamais plus de 19 s sous 13,1 V
 * (juste après un démarrage), médiane 14,56 V en roulant.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#define TS_SLEEP_MV 13100u        /* sleep_volt d'usine */
#define TS_WAKE_DELTA_MV 100u     /* réveil à sleep_volt + 0,1 V : wakeup_volt (13,5) n'est pas lu en 4.52p */
#define TS_SLEEP_DELAY_MS 300000u /* sleep_time d'usine : 5 min */
#define TS_WAKE_CONFIRM_MS 1000u  /* tension stable avant de redémarrer */
#define TS_READ_PERIOD_MS 3000u   /* lecture de la tension, éveillé */
#define TS_NAP_MS 2000u           /* durée d'un light sleep, endormi */
#define TS_CHIP_RETRIES 6u        /* puce OBD trouvée éveillée : nouveaux endormissements avant d'abandonner */

typedef enum { TS_NORMAL, TS_LOW_VOLTAGE, TS_SLEEPING, TS_WAKE_PENDING } ts_state_t;
typedef enum { TS_NONE, TS_ENTER_SLEEP, TS_WAKE } ts_action_t;

typedef enum { TS_CHIP_KEEP, TS_CHIP_RETRY, TS_CHIP_GIVE_UP } ts_chip_action_t;

typedef struct {
    ts_state_t state;
    uint64_t since_ms;
    bool forced;
} ts_t;

/* Surveillance de la puce OBD pendant la veille ; à zéro au départ. */
typedef struct {
    uint8_t retries;
    bool given_up;
} ts_chip_t;

void ts_init(ts_t *s);
/* Une lecture de tension (ts_battery_mv). host : ordinateur branché, la veille attend qu'il parte. TS_ENTER_SLEEP
 * n'est rendu qu'une fois, à la transition ; TS_WAKE l'est tant que la tension tient (l'appelant redémarre). */
ts_action_t ts_step(ts_t *s, uint32_t battery_mv, bool host, uint64_t now_ms);
/* Force la veille (commande XS, essais) : rend TS_ENTER_SLEEP au prochain ts_step, sauf tension déjà au-dessus du
 * seuil de réveil, qui ferait redémarrer aussitôt. */
void ts_force_sleep(ts_t *s);
/* Tension batterie depuis des lectures calibrées de GPIO4 (pont 620 k / 62 k + suiveur) : moyenne × 11, + 0,1 V,
 * arrondie au dixième, comme read_ss_adc_voltage. 0 si aucune lecture. */
uint32_t ts_battery_mv(uint32_t sum_adc_mv, uint32_t samples);
/* Puce OBD relue à chaque réveil d'un light sleep, comme wican-fw. Endormie : rien à faire, le compte repart de zéro.
 * Éveillée : TS_CHIP_RETRY (la rendormir), TS_CHIP_RETRIES fois de suite au plus, puis TS_CHIP_GIVE_UP, rendu une
 * seule fois (l'appelant la met en reset ; wican-fw redémarre). Après l'abandon : plus rien. */
ts_chip_action_t ts_chip_step(ts_chip_t *c, bool asleep);
