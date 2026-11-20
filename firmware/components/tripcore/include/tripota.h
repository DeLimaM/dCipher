/*
 * Firmware updates over the air, the part without ESP-IDF (also built on the host): the NAS manifest and the decision
 * to install. The download, the signature check and the switch of boot partition are in main/ota.c.
 *
 * Manifest served by the NAS (GET /api/firmware?format=text), one directive per line:
 *   dcipher-firmware 1
 *   version <application version, as in the image's esp_app_desc_t>
 *   size <bytes of the signed image>
 *   sha256 <64 hex digits of the image>
 *   end
 * Unknown directives are ignored (added by a newer NAS).
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TOTA_MAX_TEXT 512u
#define TOTA_VERSION_SIZE 32u /* esp_app_desc_t.version */

typedef struct {
    char version[TOTA_VERSION_SIZE];
    uint32_t size;
    uint8_t sha256[32];
} tota_manifest_t;

/* False if a line is missing, malformed or out of bounds; *out is only filled if everything passes. */
bool tota_parse(const char *text, size_t len, tota_manifest_t *out);

typedef enum {
    TOTA_NONE,     /* the image served is the one running */
    TOTA_REJECTED, /* the image served already failed here (rolled back): never installed again */
    TOTA_TOO_BIG,  /* larger than the update slot */
    TOTA_INSTALL,
} tota_decision_t;

/* `running`: version of the running image; `rejected`: version of the image the bootloader rolled back, "" if none. */
tota_decision_t tota_decide(const tota_manifest_t *m, const char *running, const char *rejected, uint32_t slot_size);

/* Name of a decision, for the status sent to the NAS. */
const char *tota_decision_name(tota_decision_t d);
