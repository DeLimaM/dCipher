/*
 * Mali-200 PP (fragment processor) job, run on the job's registers: the render list is walked tile by tile and each
 * tile is written to the colour write-back targets. This part has no QEMU dependency, so that it is tested on the
 * host (tests/medianav_host/mali_pp_test.c); medianav.c gives it the GPU's view of memory through the Mali MMU.
 *
 * Register bank of a PP job, offsets as in Lima's lima_pp_frame_reg and lima_pp_wb_reg (frame registers from 0x00,
 * write-back units at 0x100, 0x200 and 0x300).
 */
#ifndef MALI_PP_H
#define MALI_PP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define MALI_PP_FRAME_RENDER_LIST 0x00
#define MALI_PP_FRAME_CLEAR_COLOR 0x18
#define MALI_PP_WB_UNITS 3
#define MALI_PP_WB_BASE(unit) (0x100 + 0x100 * (unit))
#define MALI_PP_WB_TYPE 0x00
#define MALI_PP_WB_ADDRESS 0x04
#define MALI_PP_WB_PIXEL_FORMAT 0x08
#define MALI_PP_WB_LAYOUT 0x10
#define MALI_PP_WB_PITCH 0x14 /* in 8-byte units */
#define MALI_PP_WB_COLOUR 2
#define MALI_PP_PIXEL_B5G6R5 0
#define MALI_PP_LAYOUT_LINEAR 0
/* Bank words that mali_pp_run reads: up to the last write-back unit's pitch. */
#define MALI_PP_REGS (MALI_PP_WB_BASE(MALI_PP_WB_UNITS - 1) / 4 + 8)

#define MALI_PP_TILE 16
/* Render list commands, high word of each 64-bit command (low word first in memory), as Lima's
 * lima_generate_pp_stream writes them: a tile position (x in bits 0-7, y in bits 8-15), a call of the tile's polygon
 * list block (its address in the low word), and the end of the list. */
#define MALI_PP_CMD_TILE 0xb8000000u
#define MALI_PP_CMD_TILE_MASK 0xff000000u
#define MALI_PP_CMD_CALL 0xb0000000u
#define MALI_PP_CMD_END 0xbc000000u
/* Commands read before a render list is taken for one that never ends (a 4096 x 4096 frame has 65536 tiles of two
 * commands each). */
#define MALI_PP_MAX_COMMANDS (1u << 17)

typedef struct MaliPpMemory {
    void *opaque;
    /* Copy len bytes at a Mali virtual address; false when a page of it is not mapped. */
    bool (*read)(void *opaque, uint32_t va, void *buf, uint32_t len);
    bool (*write)(void *opaque, uint32_t va, const void *buf, uint32_t len);
    /* One line on what the job could not do (unknown command, unmapped memory, write-back left out). */
    void (*log)(void *opaque, const char *line);
} MaliPpMemory;

typedef struct MaliPpStats {
    unsigned tiles; /* tiles finished, each written to every accepted write-back unit whose target is mapped */
    unsigned calls; /* polygon list calls, not run */
    bool ended;     /* the list reached its end command */
} MaliPpStats;

/* 16-bit pixel of a clear colour register (0xAABBGGRR, 8 bits per channel), each channel cut to its top bits. */
uint16_t mali_pp_rgb565(uint32_t clear_color);

/* Runs the job described by regs (MALI_PP_REGS words of the PP bank) against mem. */
MaliPpStats mali_pp_run(const uint32_t *regs, const MaliPpMemory *mem);

#endif
