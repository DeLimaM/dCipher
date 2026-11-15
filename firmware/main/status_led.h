/* LED d'état : une tâche affiche ce que fait la carte, dans les deux modes. Couleurs et motifs : tn_led_rgb
 * (tripnet.h), en C pur compilé aussi sur l'hôte. Ici, seulement l'état courant et l'écriture sur la LED (board.h). */
#pragma once

#include <stdbool.h>

#include "tripnet.h"

/* À appeler une fois, le mode choisi : bridge = pont slcan, sinon enregistreur autonome. */
void status_led_start(bool bridge);
/* Contrôleur CAN ouvert ou fermé (main.c). Compte en mode pont : canal ouvert. */
void status_led_can_open(bool open);
/* Enregistreur : capture en cours. */
void status_led_capturing(bool capturing);
/* Enregistreur : archive indisponible (ni microSD, ni flash interne), rien ne s'enregistre. */
void status_led_fault(bool fault);
/* Enregistreur : motif réseau. Le même motif redemandé ne repart pas de zéro. */
void status_led_net(tn_led_t pattern);
/* Enregistreur, hors connexion : une fois le motif de fin joué, recherche (des secteurs attendent) ou rien. */
void status_led_net_idle(bool searching);
/* Avant la veille : LED éteinte, tâche arrêtée. Rend la main quand c'est fait, 1 s au plus. */
void status_led_park(void);
