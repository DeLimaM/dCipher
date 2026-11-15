/*
 * Liste d'interrogation de la carte : la dernière reçue du NAS (GET /api/poll?format=text), gardée en NVS (espace
 * « voiture », clé « plan »), ou à défaut celle compilée dans le firmware (poll_table.h). Format : tripcore.h.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "tripcore.h"

/* Vrai si la liste vient du NAS ; sinon *out reçoit la liste compilée. */
bool poll_plan_load(tc_poll_plan_t *out);
/* Garde `text`, déjà lu par tc_poll_plan_parse, pour les démarrages suivants. */
bool poll_plan_save(const char *text, size_t len);
