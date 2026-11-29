/*
 * Mali-200 GP polygon list builder (PLBU): its command list is walked once the vertex shader has written its
 * outputs, and each triangle of a draw is added to the polygon list of every block of tiles that its bounding box
 * touches. No QEMU dependency, so that it is tested on the host (tests/medianav_host/mali_plbu_test.c); medianav.c
 * gives it the GPU's view of memory through the Mali MMU.
 *
 * Commands as Lima's lima_gpu.h packs them (block step, tiled dimensions, block stride, viewport, primitive setup,
 * rsw_vertex_array, indexed_dest, indices, draw_arrays, draw_elements, semaphores, continue, end), and those that
 * the unit's libMali adds: 0x20000000, the address of the table of block list addresses (one word per block, row
 * after row, as the PP render list calls them; no count, unlike Lima's 0x28000000: block_w x block_h from the block
 * stride, the block step and the tiled dimensions); 0x10000103 and 0x10000104, equal to GP registers 0x10 and 0x14
 * (PLBU_ALLOC_START and _END in the Utgard driver), the bounds of the heap that full blocks continue into;
 * 0xa00001xx and 0xd0000000, skipped with no effect in the model.
 *
 * Polygon lists: what the hardware writes in a block is not documented (Lima leaves it to the hardware), so the
 * format below is the model's own. A list is a series of 8-byte commands (low word first in memory) from the block's
 * address; each block holds MALI_PLB_BLOCK_SIZE bytes, the spacing of the unit's blocks. A full block continues in a
 * chunk of the same size taken from the heap, in order from its start, through a link in its last slot; once the
 * heap has no room left, a triangle that does not fit is left out of that block, with one line logged per draw.
 *   draw state  low: RSW address               high: MALI_PLB_CMD_STATE | positions >> 4 (as rsw_vertex_array)
 *   triangle    low: i0 | i1 << 16             high: MALI_PLB_CMD_TRIANGLE | i2
 *   link        low: address of the next chunk high: MALI_PLB_CMD_LINK
 *   end         low: 0                         high: MALI_PLB_CMD_END
 * i0 to i2 are vertex numbers in the positions of the last draw state (16 bytes each: x, y, z, w as floats, window
 * coordinates); a draw state holds across links. Every block starts with an end at the block table command, and every
 * addition keeps an end after it.
 */
#ifndef MALI_PLBU_H
#define MALI_PLBU_H

#include "mali_memory.h"

#include <stdbool.h>
#include <stdint.h>

/* GP registers that mali_plbu_run reads: start and end of the PLBU command list. */
#define MALI_PLBU_CL_START 0x08
#define MALI_PLBU_CL_END 0x0c
#define MALI_PLBU_REGS 4

/* Commands read before a list is taken for one that never reaches its end. */
#define MALI_PLBU_MAX_COMMANDS (1u << 16)
#define MALI_PLB_TILE 16
#define MALI_PLB_BLOCK_SIZE 128
#define MALI_PLB_BLOCK_COMMANDS (MALI_PLB_BLOCK_SIZE / 8)
#define MALI_PLB_CMD_MASK 0xff000000u
#define MALI_PLB_CMD_STATE 0x80000000u
#define MALI_PLB_CMD_TRIANGLE 0x01000000u
#define MALI_PLB_CMD_END 0x02000000u
#define MALI_PLB_CMD_LINK 0x03000000u
/* Commands read in one polygon list, links included, before it is taken for one that never ends: a heap of
 * 512 KiB in chunks of 16 commands. */
#define MALI_PLB_MAX_LIST_COMMANDS (1u << 16)
/* Vertex numbers of a triangle command: 16 bits each. */
#define MALI_PLB_MAX_VERTEX 0xffffu
/* Primitive modes (Lima's draw commands carry the Gallium mode). */
#define MALI_PLBU_MODE_TRIANGLES 4
#define MALI_PLBU_MODE_TRIANGLE_STRIP 5
/* Index size field of primitive_setup, bits 9 and 10: 16-bit indices. */
#define MALI_PLBU_INDEX_16 2

typedef struct MaliPlbuStats {
    unsigned commands;  /* commands read, continues included */
    unsigned draws;     /* draws whose triangles were binned */
    unsigned triangles; /* triangles binned, over all draws (those outside the viewport included) */
    unsigned outside;   /* triangles that touch no block: outside the viewport, or a position not finite */
    unsigned culled;    /* triangles left out by face culling, not counted in triangles */
    unsigned refs;      /* triangle commands written, over all blocks */
    unsigned chunks;    /* heap chunks taken by full blocks */
    unsigned lost;      /* triangle references left out of full blocks, the heap having no room left */
    unsigned skipped;   /* draws left out: state missing, unsupported mode or setup, unmapped memory */
    bool ended;         /* the list reached its end command or the end address of the GP registers */
} MaliPlbuStats;

/* Runs the PLBU command list of a GP job (regs: MALI_PLBU_REGS words of the GP bank) against mem. */
MaliPlbuStats mali_plbu_run(const uint32_t *regs, const MaliMemory *mem);

#endif
