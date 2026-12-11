/* Backtrace helpers of ESP-IDF v6.0.3 (esp_debug_helpers.h), for reset_info.c's panic wrapper. */
#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t pc;
    uint32_t sp;
    uint32_t next_pc;
    const void *exc_frame;
} esp_backtrace_frame_t;

bool esp_backtrace_get_next_frame(esp_backtrace_frame_t *frame);
