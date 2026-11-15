/* LED d'état : une tâche affiche ce que fait la carte, dans les deux modes. Couleurs et motifs : tn_led_rgb
 * (tripnet.h), en C pur compilé aussi sur l'hôte. Ici, seulement l'état courant et l'écriture sur la LED (board.h). */
#pragma once

#include <stdbool.h>

#include "tripnet.h"

/* À appeler une fois, le mode choisi : bridge = pont slcan, sinon enregistreur autonome. */
void status_led_start(bool bridge);
/* Enregistreur : capture en cours. */
void status_led_capturing(bool capturing);
/* Enregistreur : archive indisponible (ni microSD, ni flash interne), rien ne s'enregistre. */
void status_led_fault(bool fault);
/* Enregistreur : où en sont les données (tâche réseau). */
void status_led_net(tn_led_t state);
/* Avant la veille : LED éteinte, tâche arrêtée. Rend la main quand c'est fait, 1 s au plus. */
void status_led_park(void);
