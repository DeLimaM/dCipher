/*
 * Mali-200 GP polygon list builder: see mali_plbu.h.
 *
 * The model runs only what the lists of nngnavi.exe and gltest.exe use: triangles and triangle strips, from draw_arrays
 * starting at vertex 0 or draw_elements with 16-bit indices, with or without face culling. Any other draw is refused
 * with one logged line and left out; an unknown command stops the list. A triangle goes to every block that its
 * bounding box touches, clipped to the viewport and the frame: the PP will rasterise it within each tile, so the
 * binning only has to be conservative. A box edge that falls on a tile edge counts the tile beyond it. A block whose
 * last slot is needed takes a chunk from the heap (0x10000103 to 0x10000104) and links to it.
 *
 * Vertices: draw_arrays reads them from the positions of rsw_vertex_array, vertex n at n * 16; draw_elements from
 * indexed_dest, index i at (i - start) * 16, start being the draw's own field (the lowest index, as Lima sets it).
 * Strip triangle k takes vertices k, k + 1, k + 2, the first two swapped for odd k, as OpenGL ES orders them.
 *
 * Face culling: primitive_setup bit 17 leaves out the triangles whose signed area in the positions (window coordinates,
 * y down) is positive, bit 18 those whose area is negative, and a triangle of zero area (or of no area, a position not
 * being finite) goes whenever either bit is set. The unit's libMali sets bit 17 for glCullFace(GL_BACK) and bit 18 for
 * GL_FRONT, with the default front face, and its vertex shader flips y: a triangle counter-clockwise in OpenGL ES has a
 * negative area there. Lima's lima_draw.c packs the two bits the same way.
 */
#include "mali_plbu.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Registers that 0x100000xx commands set (low 12 bits of the second word). */
enum {
    REG_INDEXED_DEST = 0x100,
    REG_INDICES = 0x101,
    REG_ALLOC_START = 0x103,
    REG_ALLOC_END = 0x104,
    REG_VIEWPORT_BOTTOM = 0x105,
    REG_VIEWPORT_TOP = 0x106,
    REG_VIEWPORT_LEFT = 0x107,
    REG_VIEWPORT_RIGHT = 0x108,
    REG_TILED_DIMENSIONS = 0x109,
    REG_UNKNOWN1 = 0x10a,
    REG_PRIMITIVE_SETUP = 0x10b,
    REG_BLOCK_STEP = 0x10c,
    REG_DEPTH_NEAR = 0x10e,
    REG_DEPTH_FAR = 0x10f,
};

/* primitive_setup fields (lima_gpu.h, lima_draw.c). */
#define SETUP_CULL_POSITIVE 0x00020000u
#define SETUP_CULL_NEGATIVE 0x00040000u
#define SETUP_INDEX_SIZE(v) (((v) >> 9) & 3)

/* Shifts larger than this would make blocks wider than the 256 tiles that tiled_dimensions can give. */
#define MAX_SHIFT 8

enum { VIEWPORT_LEFT, VIEWPORT_RIGHT, VIEWPORT_BOTTOM, VIEWPORT_TOP, VIEWPORT_SIDES };

typedef struct {
    const MaliMemory *mem;
    MaliPlbuStats *stats;
    unsigned shift_w, shift_h, tiled_w, tiled_h, block_w;
    bool step_set, dimensions_set, stride_set;
    unsigned block_count;
    uint32_t *blocks;     /* address of each block's last chunk (the block itself at first); NULL until the table */
    unsigned *used;       /* commands written in each block's last chunk, its end not counted */
    unsigned *state_draw; /* number of the draw whose state each block holds last, 0 for none */
    float viewport[VIEWPORT_SIDES];
    unsigned viewport_set; /* one bit per side */
    uint32_t setup;
    uint32_t rsw, positions;
    uint32_t indexed_dest, indices;
    bool indexed_dest_set, indices_set;
    uint32_t heap_next, heap_end; /* next free chunk; both 0 until the heap commands */
    unsigned draw_number;
} Plbu;

static void __attribute__((format(printf, 2, 3))) say(const MaliMemory *mem, const char *format, ...)
{
    if (!mem->log) {
        return;
    }
    char line[128];
    va_list ap;
    va_start(ap, format);
    vsnprintf(line, sizeof(line), format, ap);
    va_end(ap);
    mem->log(mem->opaque, line);
}

static uint32_t le32(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static void put_le32(uint8_t *p, uint32_t word)
{
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(word >> (8 * i));
    }
}

static float as_float(uint32_t word)
{
    float f;
    memcpy(&f, &word, sizeof(f));
    return f;
}

static void free_blocks(Plbu *p)
{
    free(p->blocks);
    free(p->used);
    free(p->state_draw);
    p->blocks = NULL;
    p->used = p->state_draw = NULL;
    p->block_count = 0;
}

static bool write_command(Plbu *p, unsigned block, unsigned slot, uint32_t low, uint32_t high)
{
    uint8_t bytes[8];
    put_le32(bytes, low);
    put_le32(bytes + 4, high);
    uint32_t va = p->blocks[block] + slot * 8;
    if (!p->mem->write(p->mem->opaque, va, bytes, sizeof(bytes))) {
        say(p->mem, "plbu list: block %u at 0x%08x not mapped", block, va);
        return false;
    }
    return true;
}

/* Continues a full block in a heap chunk: the chunk starts with an end, then the block's end becomes a link to it.
 * 1 when linked, 0 when the heap has no room left, -1 when the chunk cannot be written (logged). */
static int chain(Plbu *p, unsigned block)
{
    /* A heap off 8 bytes, where commands could not be read back, counts as one with no room. */
    if ((p->heap_next & 7) || p->heap_end < p->heap_next || p->heap_end - p->heap_next < MALI_PLB_BLOCK_SIZE) {
        return 0;
    }
    uint32_t last = p->blocks[block], chunk = p->heap_next;
    unsigned slot = p->used[block];
    p->blocks[block] = chunk;
    if (!write_command(p, block, 0, 0, MALI_PLB_CMD_END)) {
        return -1;
    }
    /* The slot holds the block's end, written earlier, so it is mapped. */
    p->blocks[block] = last;
    (void)write_command(p, block, slot, chunk, MALI_PLB_CMD_LINK);
    p->blocks[block] = chunk;
    p->used[block] = 0;
    p->heap_next += MALI_PLB_BLOCK_SIZE;
    p->stats->chunks++;
    return 1;
}

/* Writes a command at the block's next slot, then an end after it. */
static bool append(Plbu *p, unsigned block, uint32_t low, uint32_t high)
{
    unsigned slot = p->used[block];
    if (!write_command(p, block, slot, low, high) || !write_command(p, block, slot + 1, 0, MALI_PLB_CMD_END)) {
        return false;
    }
    p->used[block]++;
    return true;
}

/* Block table command: reads the address of each block's list and starts every list empty. */
static bool block_table(Plbu *p, uint32_t table)
{
    if (!(p->step_set && p->dimensions_set && p->stride_set)) {
        say(p->mem, "plbu list: block table before the block step, tiled dimensions or block stride");
        return false;
    }
    unsigned across = (p->tiled_w + (1u << p->shift_w) - 1) >> p->shift_w;
    unsigned down = (p->tiled_h + (1u << p->shift_h) - 1) >> p->shift_h;
    if (p->block_w != across) {
        say(p->mem, "plbu list: block stride %u for %u blocks across", p->block_w, across);
        return false;
    }
    free_blocks(p);
    p->block_count = across * down;
    p->blocks = calloc(p->block_count, sizeof(*p->blocks));
    p->used = calloc(p->block_count, sizeof(*p->used));
    p->state_draw = calloc(p->block_count, sizeof(*p->state_draw));
    if (!p->blocks || !p->used || !p->state_draw) {
        say(p->mem, "plbu list: no host memory for %u blocks", p->block_count);
        return false;
    }
    for (unsigned i = 0; i < p->block_count; i++) {
        uint8_t word[4];
        if (!p->mem->read(p->mem->opaque, table + 4 * i, word, sizeof(word))) {
            say(p->mem, "plbu list: block table at 0x%08x not mapped", table + 4 * i);
            return false;
        }
        p->blocks[i] = le32(word);
        if (!write_command(p, i, 0, 0, MALI_PLB_CMD_END)) {
            return false;
        }
    }
    return true;
}

/* Adds one triangle to the blocks under its bounding box. False when a block cannot be written. */
static bool bin(Plbu *p, const float pos[3][4], const unsigned vertex[3], uint32_t positions, unsigned *lost)
{
    float min_x = fminf(fminf(pos[0][0], pos[1][0]), pos[2][0]);
    float max_x = fmaxf(fmaxf(pos[0][0], pos[1][0]), pos[2][0]);
    float min_y = fminf(fminf(pos[0][1], pos[1][1]), pos[2][1]);
    float max_y = fmaxf(fmaxf(pos[0][1], pos[1][1]), pos[2][1]);
    p->stats->triangles++;
    for (unsigned i = 0; i < 3; i++) {
        if (!isfinite(pos[i][0]) || !isfinite(pos[i][1])) {
            p->stats->outside++;
            return true;
        }
    }
    const float *v = p->viewport;
    min_x = fmaxf(min_x, fmaxf(fminf(v[VIEWPORT_LEFT], v[VIEWPORT_RIGHT]), 0));
    max_x = fminf(max_x, fminf(fmaxf(v[VIEWPORT_LEFT], v[VIEWPORT_RIGHT]), (float)(p->tiled_w * MALI_PLB_TILE)));
    min_y = fmaxf(min_y, fmaxf(fminf(v[VIEWPORT_BOTTOM], v[VIEWPORT_TOP]), 0));
    max_y = fminf(max_y, fminf(fmaxf(v[VIEWPORT_BOTTOM], v[VIEWPORT_TOP]), (float)(p->tiled_h * MALI_PLB_TILE)));
    if (min_x > max_x || min_y > max_y) {
        p->stats->outside++;
        return true;
    }
    unsigned tile_x0 = (unsigned)(min_x / MALI_PLB_TILE), tile_x1 = (unsigned)(max_x / MALI_PLB_TILE);
    unsigned tile_y0 = (unsigned)(min_y / MALI_PLB_TILE), tile_y1 = (unsigned)(max_y / MALI_PLB_TILE);
    tile_x0 = tile_x0 < p->tiled_w ? tile_x0 : p->tiled_w - 1;
    tile_x1 = tile_x1 < p->tiled_w ? tile_x1 : p->tiled_w - 1;
    tile_y0 = tile_y0 < p->tiled_h ? tile_y0 : p->tiled_h - 1;
    tile_y1 = tile_y1 < p->tiled_h ? tile_y1 : p->tiled_h - 1;
    for (unsigned by = tile_y0 >> p->shift_h; by <= tile_y1 >> p->shift_h; by++) {
        for (unsigned bx = tile_x0 >> p->shift_w; bx <= tile_x1 >> p->shift_w; bx++) {
            unsigned block = by * p->block_w + bx;
            bool state = p->state_draw[block] != p->draw_number;
            /* The commands, then an end or a link in the slot after them. */
            if (p->used[block] + state + 2 > MALI_PLB_BLOCK_COMMANDS) {
                int chained = chain(p, block);
                if (chained < 0) {
                    return false;
                }
                if (!chained) {
                    (*lost)++;
                    continue;
                }
            }
            if (state) {
                if (!append(p, block, p->rsw, MALI_PLB_CMD_STATE | positions >> 4)) {
                    return false;
                }
                p->state_draw[block] = p->draw_number;
            }
            if (!append(p, block, vertex[0] | vertex[1] << 16, MALI_PLB_CMD_TRIANGLE | vertex[2])) {
                return false;
            }
            p->stats->refs++;
        }
    }
    return true;
}

/* Number of vertex n of a draw, relative to its positions; false (logged) when it is out of the model's reach.
 * With 16-bit indices, an index minus the draw's start always fits a triangle command. */
static bool vertex_number(Plbu *p, bool indexed, unsigned start, unsigned n, unsigned *vertex)
{
    if (!indexed) {
        if (n > MALI_PLB_MAX_VERTEX) {
            say(p->mem, "plbu list: draw of more than %u vertices not run", MALI_PLB_MAX_VERTEX + 1);
            return false;
        }
        *vertex = n;
        return true;
    }
    uint8_t bytes[2];
    uint32_t va = p->indices + 2 * n;
    if (!p->mem->read(p->mem->opaque, va, bytes, sizeof(bytes))) {
        say(p->mem, "plbu list: index at 0x%08x not mapped", va);
        return false;
    }
    unsigned index = bytes[0] | bytes[1] << 8;
    if (index < start) {
        say(p->mem, "plbu list: index %u below the draw's start %u", index, start);
        return false;
    }
    *vertex = index - start;
    return true;
}

/* True when primitive_setup leaves the triangle out: see the file comment. */
static bool culled(uint32_t setup, const float pos[3][4])
{
    if (!(setup & (SETUP_CULL_POSITIVE | SETUP_CULL_NEGATIVE))) {
        return false;
    }
    float area = (pos[1][0] - pos[0][0]) * (pos[2][1] - pos[0][1]) - (pos[2][0] - pos[0][0]) * (pos[1][1] - pos[0][1]);
    if (area > 0) {
        return setup & SETUP_CULL_POSITIVE;
    }
    if (area < 0) {
        return setup & SETUP_CULL_NEGATIVE;
    }
    return true;
}

/* A draw command: its triangles binned. False when the draw is left out or stops (logged). */
static bool draw(Plbu *p, uint32_t first, uint32_t second, bool indexed)
{
    unsigned count = first >> 24 | (second & 0xffff) << 8;
    unsigned start = first & 0xffffff;
    unsigned mode = (second >> 16) & 0x1f;
    if (!p->blocks || !p->rsw || p->viewport_set != (1u << VIEWPORT_SIDES) - 1) {
        say(p->mem, "plbu list: draw before its block table, render state or viewport");
        return false;
    }
    if (mode != MALI_PLBU_MODE_TRIANGLES && mode != MALI_PLBU_MODE_TRIANGLE_STRIP) {
        say(p->mem, "plbu list: draw of mode %u not run", mode);
        return false;
    }
    uint32_t positions = p->positions;
    if (indexed) {
        if (SETUP_INDEX_SIZE(p->setup) != MALI_PLBU_INDEX_16) {
            say(p->mem, "plbu list: index size %u not read", SETUP_INDEX_SIZE(p->setup));
            return false;
        }
        if (!p->indexed_dest_set || !p->indices_set) {
            say(p->mem, "plbu list: indexed draw before its destination or indices");
            return false;
        }
        positions = p->indexed_dest;
    } else if (start) {
        say(p->mem, "plbu list: draw_arrays from vertex %u not run", start);
        return false;
    }
    if (positions & 15) {
        say(p->mem, "plbu list: positions at 0x%08x not on 16 bytes", positions);
        return false;
    }
    p->draw_number++;
    unsigned lost = 0;
    bool ok = true;
    bool strip = mode == MALI_PLBU_MODE_TRIANGLE_STRIP;
    for (unsigned t = 0; ok && t + 3 <= count; t += strip ? 1 : 3) {
        unsigned vertex[3];
        float pos[3][4];
        for (unsigned k = 0; ok && k < 3; k++) {
            unsigned n = t + (strip && (t & 1) && k < 2 ? 1 - k : k);
            ok = vertex_number(p, indexed, start, n, &vertex[k]);
            uint8_t bytes[16];
            uint32_t va = positions + vertex[k] * 16;
            if (ok && !p->mem->read(p->mem->opaque, va, bytes, sizeof(bytes))) {
                say(p->mem, "plbu list: position at 0x%08x not mapped", va);
                ok = false;
            }
            for (unsigned c = 0; ok && c < 4; c++) {
                pos[k][c] = as_float(le32(bytes + 4 * c));
            }
        }
        if (ok && culled(p->setup, pos)) {
            p->stats->culled++;
            continue;
        }
        ok = ok && bin(p, pos, vertex, positions, &lost);
    }
    if (lost) {
        say(p->mem, "plbu list: draw %u, %u triangle references left out, heap full at 0x%08x", p->draw_number, lost,
            p->heap_next);
        p->stats->lost += lost;
    }
    return ok;
}

/* A register command (0x100001xx): 1 when set, 0 for a register the model does not know, -1 for a value it refuses
 * (logged). */
static int set_register(Plbu *p, unsigned reg, uint32_t value)
{
    switch (reg) {
    case REG_INDEXED_DEST:
        p->indexed_dest = value;
        p->indexed_dest_set = true;
        return 1;
    case REG_INDICES:
        p->indices = value;
        p->indices_set = true;
        return 1;
    case REG_VIEWPORT_BOTTOM ... REG_VIEWPORT_RIGHT: {
        static const unsigned side[] = {VIEWPORT_BOTTOM, VIEWPORT_TOP, VIEWPORT_LEFT, VIEWPORT_RIGHT};
        p->viewport[side[reg - REG_VIEWPORT_BOTTOM]] = as_float(value);
        p->viewport_set |= 1u << side[reg - REG_VIEWPORT_BOTTOM];
        return 1;
    }
    case REG_TILED_DIMENSIONS:
        p->tiled_w = (value >> 24) + 1;
        p->tiled_h = ((value >> 8) & 0xff) + 1;
        p->dimensions_set = true;
        return 1;
    case REG_PRIMITIVE_SETUP:
        p->setup = value;
        return 1;
    case REG_BLOCK_STEP:
        p->shift_w = value & 0xffff;
        p->shift_h = (value >> 16) & 0xfff;
        if (p->shift_w > MAX_SHIFT || p->shift_h > MAX_SHIFT) {
            say(p->mem, "plbu list: block step 0x%08x not run", value);
            return -1;
        }
        p->step_set = true;
        return 1;
    case REG_ALLOC_START:
        p->heap_next = value;
        return 1;
    case REG_ALLOC_END:
        p->heap_end = value;
        return 1;
    case REG_UNKNOWN1:
    case REG_DEPTH_NEAR:
    case REG_DEPTH_FAR:
        return 1;
    }
    return 0;
}

MaliPlbuStats mali_plbu_run(const uint32_t *regs, const MaliMemory *mem)
{
    MaliPlbuStats stats = {0};
    Plbu p = {.mem = mem, .stats = &stats};
    uint32_t va = regs[MALI_PLBU_CL_START / 4], end = regs[MALI_PLBU_CL_END / 4];
    while (va != end) {
        if (stats.commands == MALI_PLBU_MAX_COMMANDS) {
            say(mem, "plbu list: no end within %u commands", MALI_PLBU_MAX_COMMANDS);
            goto out;
        }
        uint8_t bytes[8];
        if (!mem->read(mem->opaque, va, bytes, sizeof(bytes))) {
            say(mem, "plbu list: 0x%08x not mapped", va);
            goto out;
        }
        stats.commands++;
        uint32_t first = le32(bytes), second = le32(bytes + 4);
        uint32_t next = va + 8;
        bool known = true;
        if ((second & 0xffe00000u) == 0 || (second & 0xffe00000u) == 0x00200000u) {
            if (first || second) {
                if (draw(&p, first, second, second & 0x00200000u)) {
                    stats.draws++;
                } else {
                    stats.skipped++;
                }
            }
        } else if ((second & 0xfffff000u) == 0x10000000u) {
            int set = set_register(&p, second & 0xfff, first);
            if (set < 0) {
                goto out;
            }
            known = set > 0;
        } else if (second == 0x20000000u) {
            if (!block_table(&p, first)) {
                goto out;
            }
        } else if (second >> 28 == 0x3) {
            p.block_w = first & 0xff;
            p.stride_set = true;
        } else if (second >> 28 == 0x8) {
            p.rsw = first;
            p.positions = (second & 0x0fffffffu) << 4;
        } else if (second >> 28 == 0xf) {
            next = first;
        } else if (second == 0x50000000u) {
            stats.ended = true;
            goto out;
        } else if (second >> 24 != 0x60 && (second & 0xfffff000u) != 0xa0000000u && second != 0xd0000000u) {
            /* Left alone above: semaphores, and 0xa00001xx and 0xd0000000, which the unit's library puts after
             * the draws (the first copies to consecutive addresses; meaning not established). */
            known = false;
        }
        if (!known) {
            say(mem, "plbu list: unknown command 0x%08x 0x%08x at 0x%08x", second, first, va);
            goto out;
        }
        va = next;
    }
    stats.ended = true;
out:
    free_blocks(&p);
    return stats;
}
