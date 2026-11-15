/*
 * The board's poll list: the last one received from the NAS (GET /api/poll?format=text), kept in NVS ("voiture"
 * namespace, "plan" key), or failing that the one compiled into the firmware (poll_table.h). Format: tripcore.h.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "tripcore.h"

/* True if the list comes from the NAS; otherwise *out receives the compiled list. */
bool poll_plan_load(tc_poll_plan_t *out);
/* Keeps `text`, already read by tc_poll_plan_parse, for the following boots. */
bool poll_plan_save(const char *text, size_t len);
