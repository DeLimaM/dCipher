/*
 * Commandes de service par USB, en mode pont, canal CAN fermé : état de la carte, liste et lecture des trajets, accusé.
 * Aucun chemin vers le bus. C pur, compilé aussi sur l'hôte ; lu par src/dcipher/sync/board.py.
 * Les deux doivent changer ensemble.
 *
 *   XI                        → XI <firmware> <définitions> <en attente> <secteurs> <écrasés> <erreurs d'écriture>
 *   XL                        → XL <trajet> <secteurs> <octets> (une ligne par trajet), puis XLE <nombre>
 *   XR <trajet> <k>           → XR <k> <longueur> <crc32 hexa> <données hexa>
 *   XA <trajet> <sha256 hexa> → XA ok ; la carte recalcule l'empreinte et ne marque le trajet envoyé que si elle concorde
 *   erreur                    → XE <raison>
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "tripcore.h"

#define TU_SHA256_HEX 65u /* 64 + zéro final */

typedef struct {
    tc_ring_t *ring;
    void (*write)(void *ctx, const char *buf, size_t len);
    bool (*sha256)(void *ctx, const tc_ring_t *ring, const tc_pending_t *p, char hex[TU_SHA256_HEX]);
    void *ctx;
    const char *firmware;
    const char *defs;
    tc_pending_t cached; /* retrouver un trajet balaye tout le journal : à ne pas refaire pour chaque secteur */
    bool have_cached;
} tu_t;

void tu_handle_line(tu_t *u, const char *line, size_t len);
