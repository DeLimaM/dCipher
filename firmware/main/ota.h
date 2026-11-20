/* Firmware updates over the air from the NAS (tripota.h for the manifest and the decision). */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "esp_http_client.h"

typedef esp_http_client_handle_t (*ota_client_fn)(const char *path, esp_http_client_method_t method);

/* At the start of app_main: whether the running image still has to confirm itself, which one was rolled back. */
void ota_start(void);
/* The NAS accepted the board's token: the running image works, the bootloader keeps it from now on. */
void ota_confirm(void);
/* Image served by the NAS installed into the other slot if it is newer, complete, intact and signed with the same key.
 * Only over a known Wi-Fi, with nothing left to send and no capture (the caller checks). True if the board has to
 * restart on it. */
bool ota_check(ota_client_fn client_for);
/* JSON status fields `,"ota":{…}`; 0 if `size` is not enough. */
size_t ota_status_json(char *out, size_t size);
