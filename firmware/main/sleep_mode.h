/* Veille du WiCAN Pro (sleep_mode.c) : règle dans tripsleep.h, d'après wican-fw v4.52p. */
#pragma once

#include <stdbool.h>
#include <stddef.h>

/* Avant la veille, le mode en cours range ses affaires (enregistreur : capture écrite dans l'archive, CAN fermé,
 * Wi-Fi coupé ; pont : tâches arrêtées, CAN fermé). Appelée une fois, depuis la tâche de veille. */
typedef void (*sleep_prepare_t)(void);

/* Surveillance de la tension et veille, WiCAN Pro seulement (BOARD_HAS_SLEEP) ; sans effet sur la Waveshare. */
void sleep_mode_start(sleep_prepare_t prepare);
/* XS : veille demandée tout de suite, ordinateur branché ou non (essais). Sans effet moteur tournant. */
void sleep_mode_force(void);
/* XV : « XV <mV> <état> » puis le bilan de la veille précédente, gardé en mémoire RTC à travers le redémarrage. */
size_t sleep_mode_report(char *out, size_t size);
/* Ce démarrage est le réveil d'une veille (tension remontée) : vrai avant comme après sleep_mode_start. */
bool sleep_mode_woke(void);
