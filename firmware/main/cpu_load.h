/* CPU load of the recorder, sent with the status (tripcpu.h for the figures). */
#pragma once

#include <stdbool.h>
#include <stddef.h>

/* Starts the reading once a second, from the esp_timer task. Recorder mode only. */
void cpu_load_start(void);
/* Network activity (Wi-Fi scan, connection) started or over: the seconds in between count in the `link` phase. Network
 * task. */
void cpu_load_set_link(bool in_link);
/* `,"cpu":{…}` for the status; 0 if `size` is not enough. */
size_t cpu_load_status_json(char *out, size_t size);
