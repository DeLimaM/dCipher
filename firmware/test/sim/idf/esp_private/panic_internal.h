/* The panic handler's information (ESP-IDF v6.0.3 esp_private/panic_internal.h): reset_info.c wraps the handler. No
 * panic happens in the simulation; the wrapper is built, never called. */
#pragma once

#include <stdbool.h>

typedef void (*panic_info_dump_fn_t)(const void *frame);
typedef struct {
    int core;
    int exception;
    const char *reason;
    const char *description;
    panic_info_dump_fn_t details;
    panic_info_dump_fn_t state;
    const void *addr;
    const void *frame;
    bool pseudo_excause;
} panic_info_t;

extern bool g_panic_abort;
extern char *g_panic_abort_details;
