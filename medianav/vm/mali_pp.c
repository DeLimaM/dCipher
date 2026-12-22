/*
 * Mali-200 PP job: see mali_pp.h.
 *
 * Each tile starts from the clear colour of the frame registers, as the PP fills its tile buffer before running a
 * tile's polygon lists. Each call of the render list runs one polygon list: a draw state names the render state
 * (RSW) and the positions written by the vertex shader (x, y, z, w as floats, window coordinates, y down as the
 * target's lines), a triangle three vertex numbers in them. The triangle is rasterised inside the tile only: a pixel
 * is covered when its centre is inside, or on an edge that the tie rule below gives to it, so that two triangles
 * sharing an edge never both cover a pixel (each pixel is blended once). Varyings are interpolated linearly in
 * window space (the shaders seen load them without perspective).
 *
 * Choices, with no reference from the hardware: one sample per pixel, at its centre, even when the render state asks
 * for multisampling (nngnavi does); the tile buffer holds floats, and a pixel goes to 5-6-5 by rounding each channel
 * to 8 bits then keeping its top bits, as the clear colour does; no dithering, although the render states ask for
 * it (aux1 bit 0x2000); the tie rule (an edge from a to b covers its pixels when it goes down, or left when flat).
 *
 * Render state words modelled (Lima's lima_render_state), anything else refuses the draw with one logged line:
 *   2  blending: equation ADD for colour and alpha, factors ZERO, ONE, SRC_ALPHA or ONE_MINUS_SRC_ALPHA, colour
 *      mask RGBA (0xc in bits 24-27, as every word seen);
 *   3  depth test: function ALWAYS or LEQUAL (bits 1-3), depth write (bit 0), near and far clipping off (0x30),
 *      no polygon offset nor shader depth; the depth range of word 4 is then not used. Each tile has a depth buffer
 *      of 24-bit values, filled with the frame's clear depth; a fragment's depth is the positions' z interpolated
 *      linearly in window space, clamped to 0..1 and rounded to 24 bits, tested before the shader runs and written
 *      after it, when the colour is blended;
 *   5-7 stencil 7, 7, 0 (function ALWAYS, masks 0, no alpha test reference);
 *   8  multisample: low 12 bits 0x807 or 0x86f (triangles, alpha test ALWAYS, with or without multisampling), the
 *      colour register in bits 16-19, 20-23, 24-27 and 28-31 alike;
 *   10, 15 varyings: none (address 0, word 10 then 0 or 1 and not read: libMali sets 1 with a depth test), or up to
 *      MALI_FS_MAX_VARYINGS, as many as the shader reads, one after the other from the address of word 15, vertex n at
 *      n times the stride of aux0 bits 0-4 (in 8-byte units). Word 10 has three bits for each: 0 vec4 of floats, 1 vec2
 *      of floats, 2 vec4 and 3 vec2 of 16-bit floats; each is aligned to its own size;
 *   13 aux0: no second colour output (bits 28-31);
 *   9, 11, 12: the shader, uniforms and textures, mali_fs.h.
 */
#include "mali_pp.h"

#include "mali_fs.h"
#include "mali_plbu.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    RSW_BLEND = 2,
    RSW_DEPTH = 3,
    RSW_STENCIL_FRONT = 5,
    RSW_STENCIL_BACK = 6,
    RSW_STENCIL_TEST = 7,
    RSW_MULTI_SAMPLE = 8,
    RSW_VARYING_TYPES = 10,
    RSW_VARYINGS = 15,
};

#define DEPTH_WRITE 0x1u
#define DEPTH_FUNC(word) (((word) >> 1) & 7)
#define DEPTH_FUNC_LEQUAL 3
#define DEPTH_FUNC_ALWAYS 7
#define DEPTH_NO_CLIP 0x30u
#define DEPTH_MAX 0xffffffu
#define STENCIL_ALWAYS 7
#define MULTI_SAMPLE_SINGLE 0x807
#define MULTI_SAMPLE_MSAA 0x86f
#define BLEND_ADD 2
#define BLEND_FIXED 0xc
#define BLEND_MASK_RGBA 0xf
#define VARYING_TYPE(word, i) (((word) >> (3 * (i))) & 7)
#define VARYING_TYPES 4

typedef enum { FACTOR_ZERO, FACTOR_ONE, FACTOR_SRC_ALPHA, FACTOR_INV_SRC_ALPHA } Factor;

typedef struct {
    uint32_t rsw_va, positions;
    bool ok;
    bool run_logged; /* a fragment of this draw has failed and been logged */
    Factor src_rgb, dst_rgb, src_alpha, dst_alpha;
    bool depth_test, depth_write;
    unsigned colour_reg;
    unsigned varying_count, varying_stride;
    unsigned varying_type[MALI_FS_MAX_VARYINGS], varying_offset[MALI_FS_MAX_VARYINGS];
    uint32_t varyings;
    MaliFsDraw fs;
} Draw;

typedef struct {
    const uint32_t *regs;
    const MaliMemory *mem;
    MaliPpStats *stats;
    bool units[MALI_PP_WB_UNITS];
    float clear[4];
    uint32_t clear_depth;
    float tile[MALI_PP_TILE][MALI_PP_TILE][4]; /* [row][column] */
    uint32_t depth[MALI_PP_TILE][MALI_PP_TILE];
    unsigned x, y;
    Draw *draws;
    unsigned draw_count, next_slot;
} Pp;

static uint32_t reg(const uint32_t *regs, uint32_t offset)
{
    return regs[offset / 4];
}

static void __attribute__((format(printf, 2, 3))) say(const MaliMemory *mem, const char *format, ...)
{
    if (!mem->log) {
        return;
    }
    char line[192];
    va_list args;
    va_start(args, format);
    vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    mem->log(mem->opaque, line);
}

uint16_t mali_pp_rgb565(uint32_t clear_color)
{
    uint32_t r = clear_color & 0xff, g = (clear_color >> 8) & 0xff, b = (clear_color >> 16) & 0xff;
    return (uint16_t)((r >> 3) << 11 | (g >> 2) << 5 | (b >> 3));
}

static unsigned to_byte(float v)
{
    if (!(v > 0.0f)) {
        return 0;
    }
    return v >= 1.0f ? 255 : (unsigned)lrintf(v * 255.0f);
}

uint16_t mali_pp_colour565(const float rgba[4])
{
    return (uint16_t)((to_byte(rgba[0]) >> 3) << 11 | (to_byte(rgba[1]) >> 2) << 5 | (to_byte(rgba[2]) >> 3));
}

/* Writes the tile buffer to every write-back unit that mali_pp_run accepted; false if a target line is not mapped. */
static bool write_tile(const Pp *p)
{
    uint8_t lines[MALI_PP_TILE][MALI_PP_TILE * 2];
    for (unsigned row = 0; row < MALI_PP_TILE; row++) {
        for (unsigned col = 0; col < MALI_PP_TILE; col++) {
            uint16_t pixel = mali_pp_colour565(p->tile[row][col]);
            lines[row][2 * col] = pixel & 0xff;
            lines[row][2 * col + 1] = pixel >> 8;
        }
    }
    bool ok = true;
    for (unsigned unit = 0; unit < MALI_PP_WB_UNITS; unit++) {
        if (!p->units[unit]) {
            continue;
        }
        uint32_t base = MALI_PP_WB_BASE(unit);
        uint32_t pitch = reg(p->regs, base + MALI_PP_WB_PITCH) * 8;
        uint32_t target = reg(p->regs, base + MALI_PP_WB_ADDRESS) + p->x * MALI_PP_TILE * 2;
        for (unsigned row = 0; row < MALI_PP_TILE; row++) {
            uint32_t va = target + (p->y * MALI_PP_TILE + row) * pitch;
            if (!p->mem->write(p->mem->opaque, va, lines[row], sizeof(lines[row]))) {
                say(p->mem, "write-back %u: target 0x%08x not mapped, tile (%u, %u) left out", unit, va, p->x, p->y);
                ok = false;
                break;
            }
        }
    }
    return ok;
}

/* Colour write-back units in B5G6R5, linear: the only ones written; any other enabled unit is logged. */
static void accepted_units(const uint32_t *regs, bool *units, const MaliMemory *mem)
{
    for (unsigned unit = 0; unit < MALI_PP_WB_UNITS; unit++) {
        uint32_t base = MALI_PP_WB_BASE(unit);
        uint32_t type = reg(regs, base + MALI_PP_WB_TYPE);
        uint32_t format = reg(regs, base + MALI_PP_WB_PIXEL_FORMAT);
        uint32_t layout = reg(regs, base + MALI_PP_WB_LAYOUT);
        units[unit] = type == MALI_PP_WB_COLOUR && format == MALI_PP_PIXEL_B5G6R5 && layout == MALI_PP_LAYOUT_LINEAR;
        if (!units[unit] && type) {
            say(mem, "write-back %u: type %u format %u layout %u not written", unit, type, format, layout);
        }
    }
}

/* Blend factor codes (lima_blend_factor): 5 bits for colour, the low 4 for alpha, where the alpha bit is implied. */
static bool colour_factor(unsigned code, Factor *f)
{
    switch (code) {
    case 0x03:
        *f = FACTOR_ZERO;
        return true;
    case 0x0b:
        *f = FACTOR_ONE;
        return true;
    case 0x10:
        *f = FACTOR_SRC_ALPHA;
        return true;
    case 0x18:
        *f = FACTOR_INV_SRC_ALPHA;
        return true;
    default:
        return false;
    }
}

static bool alpha_factor(unsigned code, Factor *f)
{
    return code == 0x0 ? colour_factor(0x10, f) : code == 0x8 ? colour_factor(0x18, f) : colour_factor(code, f);
}

static bool decode_blend(uint32_t word, Draw *d)
{
    return (word & 7) == BLEND_ADD && ((word >> 3) & 7) == BLEND_ADD && ((word >> 24) & 0xf) == BLEND_FIXED &&
           word >> 28 == BLEND_MASK_RGBA && colour_factor((word >> 6) & 0x1f, &d->src_rgb) &&
           colour_factor((word >> 11) & 0x1f, &d->dst_rgb) && alpha_factor((word >> 16) & 0xf, &d->src_alpha) &&
           alpha_factor((word >> 20) & 0xf, &d->dst_alpha);
}

/* Bytes of each varying type: vec4 and vec2 of floats, vec4 and vec2 of 16-bit floats. */
static const unsigned varying_sizes[VARYING_TYPES] = {16, 8, 8, 4};

/* Checks the render state words that mali_fs.c does not read; false with the reason. */
static bool check_state(Draw *d, const uint32_t *rsw, char *why, size_t len)
{
    uint32_t ms = rsw[RSW_MULTI_SAMPLE], aux0 = rsw[MALI_RSW_AUX0];
    if (!decode_blend(rsw[RSW_BLEND], d)) {
        snprintf(why, len, "blending 0x%08x not modelled", rsw[RSW_BLEND]);
        return false;
    }
    uint32_t depth = rsw[RSW_DEPTH];
    if ((depth & ~0xfu) != DEPTH_NO_CLIP ||
        (DEPTH_FUNC(depth) != DEPTH_FUNC_ALWAYS && DEPTH_FUNC(depth) != DEPTH_FUNC_LEQUAL)) {
        snprintf(why, len, "depth test 0x%08x not modelled", depth);
        return false;
    }
    d->depth_test = DEPTH_FUNC(depth) == DEPTH_FUNC_LEQUAL;
    d->depth_write = depth & DEPTH_WRITE;
    if (rsw[RSW_STENCIL_FRONT] != STENCIL_ALWAYS || rsw[RSW_STENCIL_BACK] != STENCIL_ALWAYS ||
        rsw[RSW_STENCIL_TEST]) {
        snprintf(why, len, "stencil 0x%08x 0x%08x 0x%08x not modelled", rsw[RSW_STENCIL_FRONT],
                 rsw[RSW_STENCIL_BACK], rsw[RSW_STENCIL_TEST]);
        return false;
    }
    d->colour_reg = ms >> 28;
    if (((ms & 0xfff) != MULTI_SAMPLE_SINGLE && (ms & 0xfff) != MULTI_SAMPLE_MSAA) ||
        ((ms >> 16) & 0xfff) != d->colour_reg * 0x111 || d->colour_reg >= MALI_FS_REGS) {
        snprintf(why, len, "multisample word 0x%08x not modelled", ms);
        return false;
    }
    if (aux0 >> 28) {
        snprintf(why, len, "second colour output (aux0 0x%08x) not modelled", aux0);
        return false;
    }
    uint32_t types = rsw[RSW_VARYING_TYPES], address = rsw[RSW_VARYINGS];
    d->varyings = address;
    d->varying_stride = (aux0 & 0x1f) * 8;
    bool known = address ? !(address & 0xf) && !(types >> (3 * MALI_FS_MAX_VARYINGS)) : types <= 1;
    /* The word does not say how many there are: as many as fit in the stride, the shader's loads checked against it. */
    for (unsigned i = 0, end = 0; address && known && i < MALI_FS_MAX_VARYINGS; i++) {
        unsigned type = VARYING_TYPE(types, i);
        known = type < VARYING_TYPES;
        if (known) {
            unsigned offset = (end + varying_sizes[type] - 1) / varying_sizes[type] * varying_sizes[type];
            end = offset + varying_sizes[type];
            if (end > d->varying_stride) {
                known = !(types >> (3 * i)); /* past the stride only the zeros of absent ones */
                break;
            }
            d->varying_type[i] = type;
            d->varying_offset[i] = offset;
            d->varying_count = i + 1;
        }
    }
    if (!known || (address && !d->varying_count)) {
        snprintf(why, len, "varyings 0x%08x at 0x%08x, stride %u, not modelled", types, address, d->varying_stride);
        return false;
    }
    return true;
}

/* The draw of a state command, read on first use in the job. */
static Draw *draw_state(Pp *p, uint32_t rsw_va, uint32_t positions)
{
    for (unsigned i = 0; i < p->draw_count; i++) {
        if (p->draws[i].rsw_va == rsw_va && p->draws[i].positions == positions) {
            return &p->draws[i];
        }
    }
    Draw *d;
    if (p->draw_count < MALI_PP_DRAW_CACHE) {
        d = &p->draws[p->draw_count++];
    } else {
        d = &p->draws[p->next_slot];
        p->next_slot = (p->next_slot + 1) % MALI_PP_DRAW_CACHE;
    }
    memset(d, 0, sizeof(*d));
    d->rsw_va = rsw_va;
    d->positions = positions;
    uint32_t rsw[MALI_RSW_WORDS];
    char why[128];
    if (!p->mem->read(p->mem->opaque, rsw_va, rsw, sizeof(rsw))) {
        snprintf(why, sizeof(why), "not mapped");
    } else if (check_state(d, rsw, why, sizeof(why)) &&
               mali_fs_load(&d->fs, rsw, d->varying_count, p->mem, why, sizeof(why))) {
        d->ok = true;
        return d;
    }
    p->stats->refused++;
    say(p->mem, "render state 0x%08x: %s, draw left out", rsw_va, why);
    return d;
}

static double edge(const float *a, const float *b, double x, double y)
{
    return ((double)b[0] - a[0]) * (y - a[1]) - ((double)b[1] - a[1]) * (x - a[0]);
}

/* Tie rule for a pixel centre on the edge from a to b (the triangle on its left once oriented): see the top. */
static bool owns_edge(const float *a, const float *b)
{
    return b[1] > a[1] || (b[1] == a[1] && b[0] < a[0]);
}

static float factor(Factor f, float src_alpha)
{
    switch (f) {
    case FACTOR_ZERO:
        return 0.0f;
    case FACTOR_ONE:
        return 1.0f;
    case FACTOR_SRC_ALPHA:
        return src_alpha;
    default:
        return 1.0f - src_alpha;
    }
}

static float clamp01(float v)
{
    return v > 0.0f ? (v < 1.0f ? v : 1.0f) : 0.0f;
}

static void blend(const Draw *d, const float *colour, float *pixel)
{
    float src[4];
    for (unsigned i = 0; i < 4; i++) {
        src[i] = clamp01(colour[i]);
    }
    float a = src[3];
    for (unsigned i = 0; i < 3; i++) {
        pixel[i] = clamp01(src[i] * factor(d->src_rgb, a) + pixel[i] * factor(d->dst_rgb, a));
    }
    pixel[3] = clamp01(a * factor(d->src_alpha, a) + pixel[3] * factor(d->dst_alpha, a));
}

static bool read_vertex(Pp *p, Draw *d, unsigned vertex, float *position, float (*varying)[4])
{
    uint8_t bytes[16];
    if (!p->mem->read(p->mem->opaque, d->positions + vertex * 16, bytes, 16)) {
        say(p->mem, "positions 0x%08x: vertex %u not mapped, triangle left out", d->positions, vertex);
        return false;
    }
    memcpy(position, bytes, 16);
    for (unsigned i = 0; i < d->varying_count; i++) {
        unsigned type = d->varying_type[i];
        uint32_t va = d->varyings + vertex * d->varying_stride + d->varying_offset[i];
        if (!p->mem->read(p->mem->opaque, va, bytes, varying_sizes[type])) {
            say(p->mem, "varyings 0x%08x: vertex %u not mapped, triangle left out", d->varyings, vertex);
            return false;
        }
        float value[4] = {0.0f, 0.0f, 0.0f, 1.0f};
        if (type < 2) {
            memcpy(value, bytes, varying_sizes[type]);
        } else {
            for (unsigned c = 0; c < varying_sizes[type] / 2; c++) {
                value[c] = mali_half_to_float(bytes[2 * c] | bytes[2 * c + 1] << 8);
            }
        }
        memcpy(varying[i], value, sizeof(value));
    }
    return true;
}

/* 24-bit depth of a window-space z. */
static uint32_t depth24(double z)
{
    if (!(z > 0.0)) {
        return 0;
    }
    return z >= 1.0 ? DEPTH_MAX : (uint32_t)lrint(z * DEPTH_MAX);
}

static void shade(Pp *p, Draw *d, unsigned row, unsigned col, const double *weight, float *const *pos,
                  float (*const *varying)[4])
{
    uint32_t z = depth24(weight[0] * pos[0][2] + weight[1] * pos[1][2] + weight[2] * pos[2][2]);
    if (d->depth_test && z > p->depth[row][col]) {
        p->stats->depth_failed++;
        return;
    }
    float interpolated[MALI_FS_MAX_VARYINGS][4], colour[4];
    for (unsigned v = 0; v < d->varying_count; v++) {
        for (unsigned i = 0; i < 4; i++) {
            interpolated[v][i] = (float)(weight[0] * varying[0][v][i] + weight[1] * varying[1][v][i] +
                                         weight[2] * varying[2][v][i]);
        }
    }
    char why[128];
    if (!mali_fs_run(&d->fs, (const float (*)[4])interpolated, d->colour_reg, p->mem, colour, why, sizeof(why))) {
        if (!d->run_logged) {
            say(p->mem, "render state 0x%08x: %s, fragments left out", d->rsw_va, why);
            d->run_logged = true;
        }
        return;
    }
    blend(d, colour, p->tile[row][col]);
    if (d->depth_write) {
        p->depth[row][col] = z;
    }
    p->stats->fragments++;
}

static void triangle(Pp *p, Draw *d, const unsigned *vertex)
{
    float positions[3][4], varyings[3][MALI_FS_MAX_VARYINGS][4];
    float *pos[3] = {positions[0], positions[1], positions[2]};
    float(*varying[3])[4] = {varyings[0], varyings[1], varyings[2]};
    for (unsigned i = 0; i < 3; i++) {
        if (!read_vertex(p, d, vertex[i], pos[i], varying[i])) {
            return;
        }
    }
    p->stats->triangles++;
    double area = edge(pos[0], pos[1], pos[2][0], pos[2][1]);
    if (!isfinite(area) || area == 0.0) {
        return;
    }
    if (area < 0) {
        /* The other winding: swap two corners, so that the inside is on the left of every edge. */
        float *other_pos = pos[1], (*other_varying)[4] = varying[1];
        pos[1] = pos[2];
        pos[2] = other_pos;
        varying[1] = varying[2];
        varying[2] = other_varying;
        area = -area;
    }
    for (unsigned row = 0; row < MALI_PP_TILE; row++) {
        double y = p->y * MALI_PP_TILE + row + 0.5;
        for (unsigned col = 0; col < MALI_PP_TILE; col++) {
            double x = p->x * MALI_PP_TILE + col + 0.5;
            double w[3];
            bool inside = true;
            for (unsigned i = 0; i < 3 && inside; i++) {
                const float *a = pos[(i + 1) % 3], *b = pos[(i + 2) % 3];
                w[i] = edge(a, b, x, y);
                inside = w[i] > 0 || (w[i] == 0 && owns_edge(a, b));
            }
            if (inside) {
                double weight[3] = {w[0] / area, w[1] / area, w[2] / area};
                shade(p, d, row, col, weight, pos, varying);
            }
        }
    }
}

/* Runs the polygon list that a render list call names, in the current tile, following its links from chunk to
 * chunk. */
static void call(Pp *p, uint32_t low)
{
    uint32_t va = MALI_PP_CALL_TARGET(low);
    Draw *d = NULL;
    unsigned slot = 0;
    for (unsigned total = 0; total < MALI_PLB_MAX_LIST_COMMANDS; total++) {
        if (slot == MALI_PLB_BLOCK_COMMANDS) {
            say(p->mem, "polygon list 0x%08x: chunk with no end or link at 0x%08x", MALI_PP_CALL_TARGET(low),
                va - MALI_PLB_BLOCK_SIZE);
            return;
        }
        uint32_t command[2];
        if (!p->mem->read(p->mem->opaque, va, command, sizeof(command))) {
            say(p->mem, "polygon list: 0x%08x not mapped, tile (%u, %u)", va, p->x, p->y);
            return;
        }
        uint32_t first = command[0], second = command[1];
        if ((second & MALI_PLB_CMD_MASK) == MALI_PLB_CMD_LINK) {
            va = first;
            slot = 0;
            continue;
        }
        if ((second & 0xf0000000u) == MALI_PLB_CMD_STATE) {
            d = draw_state(p, first, (second & 0x0fffffffu) << 4);
        } else if ((second & MALI_PLB_CMD_MASK) == MALI_PLB_CMD_END) {
            return;
        } else if ((second & MALI_PLB_CMD_MASK) == MALI_PLB_CMD_TRIANGLE && d) {
            if (d->ok) {
                const unsigned vertex[3] = {first & 0xffff, first >> 16, second & 0xffff};
                triangle(p, d, vertex);
            }
        } else {
            say(p->mem, "polygon list: command 0x%08x 0x%08x at 0x%08x not modelled", second, first, va);
            return;
        }
        va += 8;
        slot++;
    }
    say(p->mem, "polygon list 0x%08x: no end within %u commands", MALI_PP_CALL_TARGET(low),
        MALI_PLB_MAX_LIST_COMMANDS);
}

static void start_tile(Pp *p, uint32_t command)
{
    p->x = command & 0xff;
    p->y = (command >> 8) & 0xff;
    for (unsigned row = 0; row < MALI_PP_TILE; row++) {
        for (unsigned col = 0; col < MALI_PP_TILE; col++) {
            memcpy(p->tile[row][col], p->clear, sizeof(p->clear));
            p->depth[row][col] = p->clear_depth;
        }
    }
}

MaliPpStats mali_pp_run(const uint32_t *regs, const MaliMemory *mem)
{
    MaliPpStats stats = {0};
    Pp *p = calloc(1, sizeof(*p));
    Draw *draws = calloc(MALI_PP_DRAW_CACHE, sizeof(*draws));
    if (!p || !draws) {
        say(mem, "no memory for the job");
        free(p);
        free(draws);
        return stats;
    }
    p->regs = regs;
    p->mem = mem;
    p->stats = &stats;
    p->draws = draws;
    accepted_units(regs, p->units, mem);
    uint32_t clear = reg(regs, MALI_PP_FRAME_CLEAR_COLOR);
    for (unsigned i = 0; i < 4; i++) {
        p->clear[i] = (float)((clear >> (8 * i)) & 0xff) / 255.0f;
    }
    p->clear_depth = reg(regs, MALI_PP_FRAME_CLEAR_DEPTH) & DEPTH_MAX;
    uint32_t va = reg(regs, MALI_PP_FRAME_RENDER_LIST);
    bool in_tile = false, done = false;
    for (unsigned n = 0; n < MALI_PP_MAX_COMMANDS && !done; n++, va += 8) {
        uint32_t command[2];
        if (!mem->read(mem->opaque, va, command, sizeof(command))) {
            say(mem, "render list: 0x%08x not mapped", va);
            done = true;
            break;
        }
        uint32_t low = command[0], high = command[1];
        if ((high & MALI_PP_CMD_TILE_MASK) == MALI_PP_CMD_TILE || high == MALI_PP_CMD_END) {
            if (in_tile && write_tile(p)) {
                stats.tiles++;
            }
            in_tile = high != MALI_PP_CMD_END;
            if (in_tile) {
                start_tile(p, high);
            } else {
                stats.ended = true;
                done = true;
            }
        } else if (high == MALI_PP_CMD_CALL) {
            stats.calls++;
            if (in_tile) {
                call(p, low);
            }
        } else {
            say(mem, "render list: unknown command 0x%08x 0x%08x at 0x%08x", high, low, va);
            done = true;
        }
    }
    if (!done) {
        say(mem, "render list: no end within %u commands", MALI_PP_MAX_COMMANDS);
    }
    free(draws);
    free(p);
    return stats;
}
