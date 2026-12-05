/* Firmware updates over the air from the NAS (tripota.h for the manifest and the decision). */
#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "esp_http_client.h"

typedef esp_http_client_handle_t (*ota_client_fn)(const char *path, esp_http_client_method_t method);
/* Whether the network may still be used: checked between two reads of the download. */
typedef bool (*ota_continue_fn)(void);

/* At the start of app_main: whether the running image still has to confirm itself, which one was rolled back. */
void ota_start(void);
/* The NAS accepted the board's token: the running image works, the bootloader keeps it from now on. */
void ota_confirm(void);
/* Whether the NAS serves an image that ota_check would install, without downloading it: the same decision. Called
 * when a session opens, over any network; the answer stays until the next ota_peek or ota_check. */
bool ota_peek(ota_client_fn client_for);
/* Image served by the NAS installed into the other slot if it is newer, complete, intact and signed with the same key.
 * Over any network, with nothing left to send and no capture (the caller checks). A download that `go_on` stops (capture, MediaNav
 * key) is dropped and tried again at the next connection. True if the board has to restart on it. */
bool ota_check(ota_client_fn client_for, ota_continue_fn go_on);
/* JSON status fields `,"ota":{…}` (`offered`: the last ota_peek found an image to install); 0 if `size` is not
 * enough. */
size_t ota_status_json(char *out, size_t size);
