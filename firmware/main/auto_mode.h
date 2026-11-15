#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "tripnet.h"

/* Sans espace (ligne XI du service USB). Le suffixe distingue la carte dans les en-têtes de trajet. */
#define FW_VERSION "auto-23" BOARD_FW_SUFFIX

typedef struct {
    char ssid[TN_SSID_SIZE];
    char pass[65];
} auto_network_t;

/* Réglages lus en NVS (espace « voiture »), écrits par tools/provision.py. */
typedef struct {
    auto_network_t net[TN_MAX_NETWORKS]; /* réseaux connus, le plus fort visible est rejoint */
    size_t net_count;
    char url[96];   /* ex. http://192.168.1.161:30131 */
    char token[80];
    auto_network_t hotspot; /* partage de connexion : passe avant net[], par Tailscale */
    char ts_key[128];       /* clé d'authentification Tailscale */
    char ts_url[96];        /* le NAS sur le tailnet, ex. http://100.99.89.56:30131 */
    bool poll;      /* false (défaut) : écoute seule, rien n'est émis sur le bus */
    bool bench;     /* trajet simulé, CAN jamais ouvert : pour éprouver flash, Wi-Fi et envoi sur la table */
} auto_config_t;

void auto_config_load(auto_config_t *cfg);
/* watch_host : un ordinateur branché en cours de route (tn_host_switch_due) ferme la capture et redémarre la carte, qui
 * choisit alors le pont slcan. host_armed : false si ce démarrage suit déjà une bascule que le pont a ratée. */
void auto_mode_start(const auto_config_t *cfg, bool watch_host, bool host_armed);
/* Avant la veille (sleep_mode.c) : capture fermée et écrite, CAN fermé, LED éteinte, Wi-Fi coupé, tâches arrêtées. */
void auto_mode_park(void);
/* Une fois au démarrage : vrai si la carte vient de redémarrer pour un ordinateur. La marque est effacée. */
bool auto_host_restart_marked(void);
