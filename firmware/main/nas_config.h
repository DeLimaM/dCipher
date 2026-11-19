/*
 * Board settings received from the NAS (GET /api/config?format=text, format: tripconf.h), kept in NVS ("voiture"
 * namespace, "config" key) and applied at the next boot on top of the provisioned bootstrap (auto_config_load). Over a
 * known Wi-Fi, the board restarts as soon as it has kept them (auto_mode.c).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "tripconf.h"

/* True if a readable copy is kept; *out is only filled then. */
bool nas_config_load(tcfg_t *out);
/* Keeps `text`, already read by tcfg_parse, for the following boots. */
bool nas_config_save(const char *text, size_t len);
