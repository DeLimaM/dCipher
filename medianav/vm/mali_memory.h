/*
 * The GPU's view of memory, as the job models (mali_pp.c, mali_gp.c) use it: medianav.c reads and writes through the
 * Mali MMU, the host tests through a few regions of host memory.
 */
#ifndef MALI_MEMORY_H
#define MALI_MEMORY_H

#include <stdbool.h>
#include <stdint.h>

typedef struct MaliMemory {
    void *opaque;
    /* Copy len bytes at a Mali virtual address; false when a page of it is not mapped. */
    bool (*read)(void *opaque, uint32_t va, void *buf, uint32_t len);
    bool (*write)(void *opaque, uint32_t va, const void *buf, uint32_t len);
    /* One line on what the job could not do (unknown command or instruction, unmapped memory...). */
    void (*log)(void *opaque, const char *line);
} MaliMemory;

#endif
