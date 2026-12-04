/*
 * Internal RAM report sent to the NAS with the status, in plain C (also built on the host).
 *
 * ESP-IDF keeps one lowest-free value per heap region since boot. During a connection to the NAS the firmware also
 * watches a window (heap_caps_monitor_local_minimum_free_size_start): while it is open, ESP-IDF returns the lowest
 * value of the window instead of the boot one, and folds it back into the boot value when the window closes. This
 * module keeps both figures apart for the report:
 * - `internal_min`: lowest internal RAM free since boot (boot value when the window opened, or the window's if lower);
 * - `link_min`: lowest during the connection in progress; `last_link_min`: lowest of the previous connection, whole;
 * - `largest`: largest free internal block now;
 * - `refused`: allocations ESP-IDF could not satisfy since boot (heap_caps_register_failed_alloc_callback), with the
 *   size, capabilities and allocator function of the last one.
 * Like ESP-IDF's own figure, each minimum adds up the lowest point of every region, reached at possibly different
 * moments: a floor, not a single instant.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    bool in_link;
    bool has_last;            /* a connection has ended since boot */
    uint32_t boot_min_before; /* boot minimum when the current window opened */
    uint32_t last_link_min;
} th_t;

/* Values read when the status is built. `reported_min`: what heap_caps_get_minimum_free_size returns right now (window
 * minimum during a connection, boot minimum otherwise). `refused_in`: NULL if nothing was refused. */
typedef struct {
    uint32_t free;
    uint32_t reported_min;
    uint32_t largest;
    uint32_t refused;
    uint32_t refused_size;
    uint32_t refused_caps;
    const char *refused_in;
} th_sample_t;

void th_init(th_t *h);
/* Connection starting: `boot_min`, the boot minimum read just before the window opens. */
void th_link_start(th_t *h, uint32_t boot_min);
/* Connection over: `link_min`, the window minimum read just before it closes. No effect outside a connection. */
void th_link_end(th_t *h, uint32_t link_min);
/* `,"heap":{…}` for the status. 0 if `size` is not enough. */
size_t th_json(char *out, size_t size, const th_t *h, const th_sample_t *s);
