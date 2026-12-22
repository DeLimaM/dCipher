/*
 * Host test of medianav/vm/mali_pp.c and mali_fs.c, built with AddressSanitizer. The GPU's memory is three regions
 * of host memory (render list, target, data: polygon lists, render states, positions, varyings, shaders, uniforms,
 * texture); an access that does not fit in one of them is unmapped. Each case prints the job's stats, the lines it
 * logged and what it found in the target, for test_medianav_mali.py to compare.
 */
#include "mali_pp.h"
#include "mali_plbu.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LIST_VA 0x40000000u
#define TARGET_VA 0x40200000u
#define DATA_VA 0x40100000u
#define UNMAPPED_VA 0x60000000u
/* A frame of 3 x 2 tiles in a target with a spare line of bytes after it. */
#define WIDTH 48
#define HEIGHT 32
#define PITCH (WIDTH * 2)
#define TARGET_SIZE (PITCH * HEIGHT + PITCH)
#define FILL 0xaa
#define DATA_SIZE 0x8000u

#define EMPTY_LIST (DATA_VA + 0x0000)
#define PLIST(n) (DATA_VA + 0x0100 + 0x80 * (n))
#define RSW(n) (DATA_VA + 0x1000 + 0x40 * (n))
#define POSITIONS (DATA_VA + 0x2000)
#define VARYINGS (DATA_VA + 0x2400)
#define SHADER_FLAT (DATA_VA + 0x3000)
#define SHADER_TEXTURED (DATA_VA + 0x3100)
#define UTABLE (DATA_VA + 0x3200)
#define UDATA (DATA_VA + 0x3240)
#define TTABLE (DATA_VA + 0x3300)
#define DESC (DATA_VA + 0x3340)
#define TEXELS (DATA_VA + 0x4000)
/* Per-draw uniform table and data of the depth cases. */
#define DRAW_UTABLE(n) (DATA_VA + 0x5000 + 0x20 * (n))

/* Blend words: gltest's (ADD, ONE, ZERO), nngnavi's (ADD, SRC_ALPHA, ONE_MINUS_SRC_ALPHA), a SUBTRACT. */
#define BLEND_REPLACE 0xfc3b1ad2u
#define BLEND_OVER 0xfc80c412u
#define BLEND_SUBTRACT 0xfc3b1ad0u

typedef struct {
    uint32_t va, size;
    uint8_t *data;
} Region;

static Region regions[3];

static uint8_t *find(uint32_t va, uint32_t len)
{
    for (unsigned i = 0; i < 3; i++) {
        Region *r = &regions[i];
        if (r->data && va >= r->va && len <= r->size && va - r->va <= r->size - len) {
            return r->data + (va - r->va);
        }
    }
    return NULL;
}

static bool read_va(void *opaque, uint32_t va, void *buf, uint32_t len)
{
    (void)opaque;
    uint8_t *p = find(va, len);
    if (p) {
        memcpy(buf, p, len);
    }
    return p != NULL;
}

static bool write_va(void *opaque, uint32_t va, const void *buf, uint32_t len)
{
    (void)opaque;
    uint8_t *p = find(va, len);
    if (p) {
        memcpy(p, buf, len);
    }
    return p != NULL;
}

static void log_line(void *opaque, const char *line)
{
    (void)opaque;
    printf("  log %s\n", line);
}

static const MaliMemory memory = {NULL, read_va, write_va, log_line};

static uint8_t list[1u << 20];
static uint8_t target[TARGET_SIZE];
static uint8_t data[DATA_SIZE];
static unsigned commands;

static void put32(uint32_t va, uint32_t value)
{
    uint8_t *p = find(va, 4);
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(value >> (8 * i));
    }
}

static void putf(uint32_t va, float f)
{
    uint32_t w;
    memcpy(&w, &f, 4);
    put32(va, w);
}

static void command(uint32_t low, uint32_t high)
{
    uint8_t *p = list + 8 * commands++;
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(low >> (8 * i));
        p[4 + i] = (uint8_t)(high >> (8 * i));
    }
}

static uint32_t call_word(uint32_t polygon_list)
{
    return 0xe0000002u | polygon_list >> 3;
}

static void tile_calling(unsigned x, unsigned y, uint32_t polygon_list)
{
    command(0, MALI_PP_CMD_TILE | x | y << 8);
    command(call_word(polygon_list), MALI_PP_CMD_CALL);
}

static void tile(unsigned x, unsigned y)
{
    tile_calling(x, y, EMPTY_LIST);
}

/* Every tile of the frame calls polygon_list, then the end. */
static void frame_calling(uint32_t polygon_list)
{
    for (unsigned y = 0; y < HEIGHT / MALI_PP_TILE; y++) {
        for (unsigned x = 0; x < WIDTH / MALI_PP_TILE; x++) {
            tile_calling(x, y, polygon_list);
        }
    }
    command(0, MALI_PP_CMD_END);
}

/* Polygon list commands in the PLBU model's format. */
static uint32_t plist_at;
static void plist(uint32_t va)
{
    plist_at = va;
}
static void plist_command(uint32_t low, uint32_t high)
{
    put32(plist_at, low);
    put32(plist_at + 4, high);
    plist_at += 8;
}
static void state(uint32_t rsw, uint32_t positions)
{
    plist_command(rsw, MALI_PLB_CMD_STATE | positions >> 4);
}
static void triangle(unsigned a, unsigned b, unsigned c)
{
    plist_command(a | b << 16, MALI_PLB_CMD_TRIANGLE | c);
}
static void end(void)
{
    plist_command(0, MALI_PLB_CMD_END);
}
static void link(uint32_t chunk)
{
    plist_command(chunk, MALI_PLB_CMD_LINK);
}

static void position(unsigned n, float x, float y)
{
    putf(POSITIONS + 16 * n, x);
    putf(POSITIONS + 16 * n + 4, y);
    putf(POSITIONS + 16 * n + 8, 0.5f);
    putf(POSITIONS + 16 * n + 12, 1.0f);
}

static void uv(unsigned n, float u, float v)
{
    putf(VARYINGS + 8 * n, u);
    putf(VARYINGS + 8 * n + 4, v);
}

/* Fragment shaders, as Lima's disassembler reads them: "load.u 0, mov.v1 $0 ^uniform, stop" and
 * "load.v ^discard.xy 0.xy, texld 0, mov.v1 $0 ^texture, stop". */
static const uint32_t flat_code[] = {0x00001224u, 0x00000800u, 0x201c9e00u, 0x000f9e07u};
static const uint32_t textured_code[] = {0x000011a6u, 0x3f003c20u, 0x00000000u, 0x00000000u, 0x03900e4eu,
                                         0x000007cfu};

/* Render state words of a draw that passes every check of the model. */
static void render_state(uint32_t va, uint32_t blend, bool textured)
{
    uint32_t w[16] = {0};
    w[2] = blend;
    w[3] = 0x3e;
    w[4] = 0xffff0000u;
    w[5] = 7;
    w[6] = 7;
    w[8] = 0xf807;
    if (textured) {
        w[9] = SHADER_TEXTURED | 6;
        w[10] = 1;
        w[12] = TTABLE;
        w[13] = 1u << 14 | 0x20 | 1;
        w[15] = VARYINGS;
    } else {
        w[9] = SHADER_FLAT | 4;
        w[11] = UTABLE;
        w[13] = 0x80;
    }
    for (unsigned i = 0; i < 16; i++) {
        put32(va + 4 * i, w[i]);
    }
}

/* Fragment uniform 0 as 16-bit floats. */
static void colour(uint16_t r, uint16_t g, uint16_t b, uint16_t a)
{
    put32(UTABLE, UDATA);
    put32(UDATA, r | (uint32_t)g << 16);
    put32(UDATA + 4, b | (uint32_t)a << 16);
}

/* A 2 x 2 RGBA texture in 16 x 16 blocks: red (0, 0), green (1, 0), blue (0, 1), white (1, 1). */
static void texture(uint32_t texels)
{
    uint32_t d[16] = {0};
    d[0] = 0x16 | 1u << 7;
    d[1] = 1u << 10;
    d[2] = 3u << 11 | 1u << 13 | 1u << 16 | 2u << 22;
    d[3] = 2u << 3;
    d[6] = 3u << 13 | (texels >> 6) << 30;
    d[7] = (texels >> 6) >> 2;
    put32(TTABLE, DESC);
    for (unsigned i = 0; i < 16; i++) {
        put32(DESC + 4 * i, d[i]);
    }
    const uint32_t texel[4] = {0xff0000ffu, 0xff00ff00u, 0xffffffffu, 0xffff0000u}; /* numbers 0 to 3: R, G, W, B */
    for (unsigned i = 0; i < 4; i++) {
        put32(TEXELS + 4 * i, texel[i]);
    }
}

/* Registers of a job with one B5G6R5 linear colour unit at address, the target pitch and the given clear colour. */
static void job(uint32_t *regs, uint32_t address, uint32_t clear)
{
    memset(regs, 0, MALI_PP_REGS * sizeof(*regs));
    regs[MALI_PP_FRAME_RENDER_LIST / 4] = LIST_VA;
    regs[MALI_PP_FRAME_CLEAR_COLOR / 4] = clear;
    regs[(MALI_PP_WB_BASE(0) + MALI_PP_WB_TYPE) / 4] = MALI_PP_WB_COLOUR;
    regs[(MALI_PP_WB_BASE(0) + MALI_PP_WB_ADDRESS) / 4] = address;
    regs[(MALI_PP_WB_BASE(0) + MALI_PP_WB_PIXEL_FORMAT) / 4] = MALI_PP_PIXEL_B5G6R5;
    regs[(MALI_PP_WB_BASE(0) + MALI_PP_WB_LAYOUT) / 4] = MALI_PP_LAYOUT_LINEAR;
    regs[(MALI_PP_WB_BASE(0) + MALI_PP_WB_PITCH) / 4] = PITCH / 8;
}

static void start(const char *name)
{
    printf("%s\n", name);
    memset(list, 0, sizeof(list));
    memset(target, FILL, sizeof(target));
    memset(data, 0, sizeof(data));
    commands = 0;
    regions[0] = (Region){LIST_VA, sizeof(list), list};
    regions[1] = (Region){TARGET_VA, sizeof(target), target};
    regions[2] = (Region){DATA_VA, sizeof(data), data};
    plist(EMPTY_LIST);
    end();
    memcpy(data + (SHADER_FLAT - DATA_VA), flat_code, sizeof(flat_code));
    memcpy(data + (SHADER_TEXTURED - DATA_VA), textured_code, sizeof(textured_code));
}

static void stats_line(MaliPpStats stats)
{
    printf("  tiles %u calls %u triangles %u fragments %u refused %u ended %d\n", stats.tiles, stats.calls,
           stats.triangles, stats.fragments, stats.refused, stats.ended);
}

static uint16_t pixel_at(unsigned x, unsigned y)
{
    const uint8_t *p = target + y * PITCH + x * 2;
    return (uint16_t)(p[0] | p[1] << 8);
}

/* Prints the stats, then which tiles hold the pixel, which still hold the fill, and whether the spare line is intact. */
static void report(MaliPpStats stats, uint16_t pixel)
{
    stats_line(stats);
    char map[2][4] = {"???", "???"};
    for (unsigned y = 0; y < HEIGHT / MALI_PP_TILE; y++) {
        for (unsigned x = 0; x < WIDTH / MALI_PP_TILE; x++) {
            bool all_pixel = true, all_fill = true;
            for (unsigned row = 0; row < MALI_PP_TILE; row++) {
                for (unsigned col = 0; col < MALI_PP_TILE; col++) {
                    uint16_t p = pixel_at(x * MALI_PP_TILE + col, y * MALI_PP_TILE + row);
                    all_pixel &= p == pixel;
                    all_fill &= p == (FILL | FILL << 8);
                }
            }
            map[y][x] = all_pixel ? 'P' : all_fill ? '.' : '?';
        }
    }
    bool spare = true;
    for (unsigned i = PITCH * HEIGHT; i < TARGET_SIZE; i++) {
        spare &= target[i] == FILL;
    }
    printf("  target %s/%s spare %s\n", map[0], map[1], spare ? "intact" : "written");
}

/* Prints the stats, then each pixel value of the frame with its count and its bounding box. */
static void histogram(MaliPpStats stats)
{
    stats_line(stats);
    unsigned seen = 0;
    uint16_t values[16];
    for (unsigned i = 0; i < WIDTH * HEIGHT && seen < 16; i++) {
        uint16_t p = pixel_at(i % WIDTH, i / WIDTH);
        bool known = false;
        for (unsigned j = 0; j < seen; j++) {
            known |= values[j] == p;
        }
        if (!known) {
            values[seen++] = p;
        }
    }
    for (unsigned j = 0; j < seen; j++) {
        unsigned count = 0, x0 = WIDTH, y0 = HEIGHT, x1 = 0, y1 = 0;
        for (unsigned y = 0; y < HEIGHT; y++) {
            for (unsigned x = 0; x < WIDTH; x++) {
                if (pixel_at(x, y) == values[j]) {
                    count++;
                    x0 = x < x0 ? x : x0;
                    y0 = y < y0 ? y : y0;
                    x1 = x > x1 ? x : x1;
                    y1 = y > y1 ? y : y1;
                }
            }
        }
        printf("  %04x x%u in (%u, %u)-(%u, %u)\n", values[j], count, x0, y0, x1, y1);
    }
}

static MaliPpStats run_job(uint32_t clear)
{
    uint32_t regs[MALI_PP_REGS];
    job(regs, TARGET_VA, clear);
    return mali_pp_run(regs, &memory);
}

/* A job with a clear depth; prints the pixels its depth test left out, then the histogram. */
static void run_depth_job(uint32_t clear, uint32_t clear_depth)
{
    uint32_t regs[MALI_PP_REGS];
    job(regs, TARGET_VA, clear);
    regs[MALI_PP_FRAME_CLEAR_DEPTH / 4] = clear_depth;
    MaliPpStats stats = mali_pp_run(regs, &memory);
    printf("  depth failed %u\n", stats.depth_failed);
    histogram(stats);
}

static void clear_cases(void)
{
    uint32_t regs[MALI_PP_REGS];

    /* Five of the six tiles, in the order of a render list, then the end: the sixth stays as it was. */
    start("five tiles");
    tile(0, 0);
    tile(1, 0);
    tile(1, 1);
    tile(0, 1);
    tile(2, 0);
    command(0, MALI_PP_CMD_END);
    report(run_job(0xff3366cc), 0xcb26);

    start("unknown command");
    tile(0, 0);
    command(0x5678, 0x12345678);
    command(0, MALI_PP_CMD_END);
    report(run_job(0xff3366cc), 0xcb26);

    start("render list not mapped");
    job(regs, TARGET_VA, 0xff3366cc);
    regs[MALI_PP_FRAME_RENDER_LIST / 4] = UNMAPPED_VA;
    report(mali_pp_run(regs, &memory), 0xcb26);

    /* Unit 1 is a colour unit in another pixel format, unit 2 one in B5G6R5 with a block layout: both logged, unit 0
     * still written. */
    start("other units");
    tile(2, 1);
    command(0, MALI_PP_CMD_END);
    job(regs, TARGET_VA, 0xff99331a);
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_TYPE) / 4] = MALI_PP_WB_COLOUR;
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_ADDRESS) / 4] = TARGET_VA;
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_PIXEL_FORMAT) / 4] = 3;
    regs[(MALI_PP_WB_BASE(2) + MALI_PP_WB_TYPE) / 4] = MALI_PP_WB_COLOUR;
    regs[(MALI_PP_WB_BASE(2) + MALI_PP_WB_LAYOUT) / 4] = 3;
    report(mali_pp_run(regs, &memory), 0x1993);

    /* The target's last line is past the region: the tile is left out, its other lines are written. */
    start("target not mapped");
    tile(0, 0);
    tile(0, 1);
    command(0, MALI_PP_CMD_END);
    regions[1].size = PITCH * (HEIGHT - 1);
    report(run_job(0xff3366cc), 0xcb26);
    regions[1].size = sizeof(target);

    start("target elsewhere");
    tile(0, 0);
    command(0, MALI_PP_CMD_END);
    job(regs, UNMAPPED_VA, 0xff3366cc);
    report(mali_pp_run(regs, &memory), 0xcb26);

    /* A call before the first tile is counted and not run. */
    start("no end");
    while (commands < MALI_PP_MAX_COMMANDS) {
        command(call_word(EMPTY_LIST), MALI_PP_CMD_CALL);
    }
    report(run_job(0xff3366cc), 0xcb26);
}

/* A quad from (4, 4) to (44, 28) over all six tiles, two triangles sharing its diagonal, which goes through pixel
 * centres such as (41.5, 5.5). */
static void quad_positions(void)
{
    position(0, 4, 28);
    position(1, 44, 28);
    position(2, 4, 4);
    position(3, 44, 4);
}

static void quad_cases(void)
{
    /* Half-transparent red over a blue clear: (0.5, 0, 0.5) everywhere inside, 0x8010; a pixel blended twice would
     * be 0xc008. The second case gives the second triangle the other winding. */
    const unsigned second[2][3] = {{2, 1, 3}, {1, 2, 3}};
    const char *names[2] = {"blended quad", "blended quad, mixed windings"};
    for (unsigned n = 0; n < 2; n++) {
        start(names[n]);
        quad_positions();
        colour(0x3c00, 0, 0, 0x3800);
        render_state(RSW(0), BLEND_OVER, false);
        plist(PLIST(0));
        state(RSW(0), POSITIONS);
        triangle(0, 1, 2);
        triangle(second[n][0], second[n][1], second[n][2]);
        end();
        frame_calling(PLIST(0));
        histogram(run_job(0xffff0000u));
    }

    /* The blended quad again, its polygon list continued in chunks as the PLBU model writes a full block: the draw
     * state holds across the link. In the second case the link takes the last slot of a chunk filled with states. */
    for (unsigned n = 0; n < 2; n++) {
        start(n ? "blended quad, linked from the last slot" : "blended quad, linked");
        quad_positions();
        colour(0x3c00, 0, 0, 0x3800);
        render_state(RSW(0), BLEND_OVER, false);
        plist(PLIST(0));
        for (unsigned i = 0; i < (n ? MALI_PLB_BLOCK_COMMANDS - 1 : 1); i++) {
            state(RSW(0), POSITIONS);
        }
        if (!n) {
            triangle(0, 1, 2);
        }
        link(PLIST(2));
        plist(PLIST(2));
        if (n) {
            triangle(0, 1, 2);
        }
        triangle(2, 1, 3);
        end();
        frame_calling(PLIST(0));
        histogram(run_job(0xffff0000u));
    }

    /* The same quad replacing the clear colour: 0.2, 0.9, 0.4 as gltest's triangle (16-bit floats 3266 3b33 3666). */
    start("replaced quad");
    quad_positions();
    colour(0x3266, 0x3b33, 0x3666, 0x3c00);
    render_state(RSW(0), BLEND_REPLACE, false);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    triangle(2, 1, 3);
    end();
    frame_calling(PLIST(0));
    histogram(run_job(0xff000000u));

    /* The full frame textured with the 2 x 2 texture, texture coordinate (0, 0) at the bottom left as gltest's quad:
     * red bottom left, green bottom right, blue top left, white top right, 24 x 16 pixels each. */
    start("textured quad");
    position(0, 0, HEIGHT);
    position(1, WIDTH, HEIGHT);
    position(2, 0, 0);
    position(3, WIDTH, 0);
    uv(0, 0, 0);
    uv(1, 1, 0);
    uv(2, 0, 1);
    uv(3, 1, 1);
    texture(TEXELS);
    render_state(RSW(0), BLEND_REPLACE, true);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    triangle(2, 1, 3);
    end();
    frame_calling(PLIST(0));
    histogram(run_job(0xff000000u));

    /* The same with nngnavi's multisample word and the coordinates as vec4 of 16 bytes: the same frame. */
    start("textured quad, vec4 varyings, multisample");
    position(0, 0, HEIGHT);
    position(1, WIDTH, HEIGHT);
    position(2, 0, 0);
    position(3, WIDTH, 0);
    const float uvs[4][2] = {{0, 0}, {1, 0}, {0, 1}, {1, 1}};
    for (unsigned n = 0; n < 4; n++) {
        putf(VARYINGS + 16 * n, uvs[n][0]);
        putf(VARYINGS + 16 * n + 4, uvs[n][1]);
    }
    texture(TEXELS);
    render_state(RSW(0), BLEND_REPLACE, true);
    put32(RSW(0) + 4 * 8, 0xf86f);
    put32(RSW(0) + 4 * 10, 0);
    put32(RSW(0) + 4 * 13, 1u << 14 | 0x20 | 2);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    triangle(2, 1, 3);
    end();
    frame_calling(PLIST(0));
    histogram(run_job(0xff000000u));

    /* The same with the coordinates as the second of two varyings, after a vec4 of 16-bit floats that the shader does
     * not read: as a vec2 of floats, then of 16-bit floats. The same frame. */
    for (unsigned half = 0; half < 2; half++) {
        start(half ? "textured quad, second varying in 16-bit floats" : "textured quad, second varying");
        position(0, 0, HEIGHT);
        position(1, WIDTH, HEIGHT);
        position(2, 0, 0);
        position(3, WIDTH, 0);
        for (unsigned n = 0; n < 4; n++) {
            put32(VARYINGS + 16 * n, 0x3c003c00u);
            if (half) {
                put32(VARYINGS + 16 * n + 8, (n & 1 ? 0x3c00u : 0) | (n & 2 ? 0x3c000000u : 0));
            } else {
                putf(VARYINGS + 16 * n + 8, uvs[n][0]);
                putf(VARYINGS + 16 * n + 12, uvs[n][1]);
            }
        }
        texture(TEXELS);
        render_state(RSW(0), BLEND_REPLACE, true);
        put32(SHADER_TEXTURED + 4, textured_code[1] | 2u << 18); /* varying index: the xy of varying 1 */
        put32(RSW(0) + 4 * 10, 2 | (half ? 3u : 1u) << 3);
        put32(RSW(0) + 4 * 13, 1u << 14 | 0x20 | 2);
        plist(PLIST(0));
        state(RSW(0), POSITIONS);
        triangle(0, 1, 2);
        triangle(2, 1, 3);
        end();
        frame_calling(PLIST(0));
        histogram(run_job(0xff000000u));
    }

    /* Two half-transparent quads over the left tile, one above y = 8.5 and one below: the shared edge is flat and goes
     * through the centres of line 8, which is drawn once (8010 everywhere in the tile). The lower quad has its own
     * positions with the same render state. */
    start("flat shared edge");
    colour(0x3c00, 0, 0, 0x3800);
    render_state(RSW(0), BLEND_OVER, false);
    position(0, 0, 0);
    position(1, 16, 0);
    position(2, 16, 8.5f);
    position(3, 0, 8.5f);
    position(8, 0, 8.5f);
    position(9, 16, 8.5f);
    position(10, 16, 16);
    position(11, 0, 16);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    triangle(0, 2, 3);
    state(RSW(0), POSITIONS + 8 * 16);
    triangle(0, 1, 2);
    triangle(0, 2, 3);
    end();
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    histogram(run_job(0xffff0000u));

    /* Texels not mapped: every fragment fails, one line for the draw. */
    start("texels not mapped");
    position(0, 0, HEIGHT);
    position(1, WIDTH, HEIGHT);
    position(2, 0, 0);
    texture(UNMAPPED_VA);
    render_state(RSW(0), BLEND_REPLACE, true);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    end();
    frame_calling(PLIST(0));
    histogram(run_job(0xff000000u));
}

/* Draw n of a depth case: render state RSW(n) with the depth word, its own flat colour (16-bit floats) and a
 * rectangle from (x0, y0) to (x1, y1) at depth z, as positions n * 4 to n * 4 + 3. */
static void depth_draw(unsigned n, uint32_t depth, const uint16_t *rgba, float x0, float y0, float x1, float y1,
                       float z)
{
    render_state(RSW(n), BLEND_REPLACE, false);
    put32(RSW(n) + 4 * 3, depth);
    /* Word 10 as libMali writes it for a draw without varyings: 1 with a depth test, else 0. */
    put32(RSW(n) + 4 * 10, (depth >> 1 & 7) != 7);
    put32(RSW(n) + 4 * 11, DRAW_UTABLE(n));
    put32(DRAW_UTABLE(n), DRAW_UTABLE(n) + 8);
    put32(DRAW_UTABLE(n) + 8, rgba[0] | (uint32_t)rgba[1] << 16);
    put32(DRAW_UTABLE(n) + 12, rgba[2] | (uint32_t)rgba[3] << 16);
    const float corner[4][2] = {{x0, y1}, {x1, y1}, {x0, y0}, {x1, y0}};
    for (unsigned i = 0; i < 4; i++) {
        position(4 * n + i, corner[i][0], corner[i][1]);
        putf(POSITIONS + 16 * (4 * n + i) + 8, z);
    }
    state(RSW(n), POSITIONS + 64 * n);
    triangle(0, 1, 2);
    triangle(2, 1, 3);
}

static const uint16_t RED[4] = {0x3c00, 0, 0, 0x3c00}, GREEN[4] = {0, 0x3c00, 0, 0x3c00},
                      BLUE[4] = {0, 0, 0x3c00, 0x3c00}, WHITE[4] = {0x3c00, 0x3c00, 0x3c00, 0x3c00};

static void depth_cases(void)
{
    /* LEQUAL with writes: the red left half at 0.25 hides the green frame at 0.75 there. Without writes: the white
     * frame at 0.5 shows on the right only and leaves the depth at 0.75 there, so the blue frame at 0.6 passes on the
     * right too (it would fail against 0.5 had the white frame written its depth). Left red, right blue. */
    start("depth test");
    plist(PLIST(0));
    depth_draw(0, 0x37, RED, 0, 0, 24, HEIGHT, 0.25f);
    depth_draw(1, 0x37, GREEN, 0, 0, WIDTH, HEIGHT, 0.75f);
    depth_draw(2, 0x36, WHITE, 0, 0, WIDTH, HEIGHT, 0.5f);
    depth_draw(3, 0x36, BLUE, 0, 0, WIDTH, HEIGHT, 0.6f);
    end();
    frame_calling(PLIST(0));
    run_depth_job(0xff000000u, 0x00ffffffu);

    /* ALWAYS with writes: green at 0.9 everywhere; red beyond the far plane (1.5, clamped to 1) fails; blue at 0.9
     * passes, equal depths passing LEQUAL. */
    start("depth always");
    plist(PLIST(0));
    depth_draw(0, 0x3f, GREEN, 0, 0, WIDTH, HEIGHT, 0.9f);
    depth_draw(1, 0x37, RED, 0, 0, WIDTH, HEIGHT, 1.5f);
    depth_draw(2, 0x36, BLUE, 0, 0, WIDTH, HEIGHT, 0.9f);
    end();
    frame_calling(PLIST(0));
    run_depth_job(0xff000000u, 0x00ffffffu);

    /* Clear depth 0, only its low 24 bits used: red in front of the near plane (-0.5, clamped to 0) passes, green at
     * 0.25 fails. */
    start("depth cleared to 0");
    plist(PLIST(0));
    depth_draw(0, 0x36, RED, 0, 0, WIDTH, HEIGHT, -0.5f);
    depth_draw(1, 0x36, GREEN, 0, 0, WIDTH, HEIGHT, 0.25f);
    end();
    frame_calling(PLIST(0));
    run_depth_job(0xff000000u, 0xff000000u);
}

/* One tile, one draw whose render state word `word` is set to value; the draw is refused. */
static void refused_word(const char *name, unsigned word, uint32_t value, bool textured)
{
    start(name);
    quad_positions();
    colour(0x3c00, 0, 0, 0x3c00);
    texture(TEXELS);
    render_state(RSW(0), BLEND_REPLACE, textured);
    put32(RSW(0) + 4 * word, value);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    end();
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));
}

static void refusals(void)
{
    refused_word("subtract", 2, BLEND_SUBTRACT, false);
    refused_word("alpha subtract", 2, BLEND_REPLACE & ~(7u << 3), false);
    refused_word("blend bits 24 to 27", 2, BLEND_REPLACE & ~(0xfu << 24), false);
    refused_word("constant destination factor", 2, (BLEND_REPLACE & ~(0x1fu << 11)) | 0x02u << 11, false);
    refused_word("constant destination alpha factor", 2, (BLEND_OVER & ~(0xfu << 20)) | 0x2u << 20, false);
    refused_word("colour mask", 2, (BLEND_REPLACE & 0x0fffffffu) | 0x70000000u, false);
    refused_word("constant colour factor", 2, (BLEND_REPLACE & ~(0x1fu << 6)) | 0x02u << 6, false);
    refused_word("constant alpha factor", 2, (BLEND_OVER & ~(0xfu << 16)) | 0x2u << 16, false);
    refused_word("depth function", 3, 0x3d, false);
    refused_word("depth clipping", 3, 0x0f, false);
    refused_word("depth offset", 3, 0x00010036, false);
    refused_word("stencil", 5, 0xff000007u, false);
    refused_word("stencil back", 6, 0, false);
    refused_word("alpha reference", 7, 0x00800000u, false);
    refused_word("alpha test", 8, 0xf804, false);
    refused_word("colour register copies", 8, 0x1000f807u, false);
    refused_word("colour register 12", 8, 0xccccf807u, false);
    refused_word("second colour output", 13, 0x10000080u, false);
    refused_word("varyings without address", 10, 2, false);
    refused_word("two varyings, stride of one", 10, 1 | 1u << 3, true);
    refused_word("unknown varying type", 10, 4, true);
    refused_word("varyings misaligned", 15, VARYINGS | 4, true);
    refused_word("varying stride too small", 10, 0, true); /* vec4 of 16 bytes, stride 8 */
    refused_word("shader not mapped", 9, UNMAPPED_VA | 4, false);

    /* Render state not mapped: refused once, both triangles of the tile left out. */
    start("render state not mapped");
    plist(PLIST(0));
    state(UNMAPPED_VA, POSITIONS);
    triangle(0, 1, 2);
    triangle(0, 1, 2);
    end();
    tile_calling(0, 0, PLIST(0));
    tile_calling(1, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));
}

static void polygon_list_cases(void)
{
    start("polygon list not mapped");
    tile_calling(0, 0, UNMAPPED_VA);
    command(0, MALI_PP_CMD_END);
    report(run_job(0xff000000u), 0);

    start("polygon list command");
    plist(PLIST(0));
    plist_command(0x1234, 0x04000000u);
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    start("triangle before a state");
    plist(PLIST(0));
    triangle(0, 1, 2);
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    start("polygon list without end");
    colour(0x3c00, 0, 0, 0x3c00);
    render_state(RSW(0), BLEND_REPLACE, false);
    plist(PLIST(0));
    for (unsigned i = 0; i < MALI_PLB_BLOCK_COMMANDS; i++) {
        state(RSW(0), POSITIONS);
    }
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    /* The positions of vertex 2000 are past the data region; the varyings start 16 bytes before its end, so those of
     * vertex 3 are past it too. */
    start("chunk without end");
    colour(0x3c00, 0, 0, 0x3c00);
    render_state(RSW(0), BLEND_REPLACE, false);
    plist(PLIST(0));
    link(PLIST(1));
    plist(PLIST(1));
    for (unsigned i = 0; i < MALI_PLB_BLOCK_COMMANDS; i++) {
        state(RSW(0), POSITIONS);
    }
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    start("link not mapped");
    plist(PLIST(0));
    link(UNMAPPED_VA);
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    start("chunks linked in a loop");
    plist(PLIST(0));
    link(PLIST(1));
    plist(PLIST(1));
    link(PLIST(0));
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    start("vertices not mapped");
    texture(TEXELS);
    render_state(RSW(0), BLEND_REPLACE, true);
    put32(RSW(0) + 4 * 15, DATA_VA + DATA_SIZE - 16);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2000);
    triangle(0, 1, 3);
    end();
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));

    /* A triangle with two corners at the same place, one with a corner not a number: counted, nothing covered. */
    start("degenerate triangles");
    position(0, 0, 0);
    position(1, 0, 0);
    position(2, 16, 16);
    position(3, NAN, 0);
    colour(0x3c00, 0, 0, 0x3c00);
    render_state(RSW(0), BLEND_REPLACE, false);
    plist(PLIST(0));
    state(RSW(0), POSITIONS);
    triangle(0, 1, 2);
    triangle(0, 2, 3);
    end();
    tile_calling(0, 0, PLIST(0));
    command(0, MALI_PP_CMD_END);
    stats_line(run_job(0xff000000u));
}

/* 44 draw states in 3 calls, every one with its own render state: more than the cache holds. A triangle after the
 * last one is drawn; a call before any tile does nothing. */
static void cache_case(void)
{
    start("many draw states");
    quad_positions();
    colour(0x3c00, 0, 0, 0x3c00);
    for (unsigned n = 0; n < 44; n++) {
        render_state(RSW(n), BLEND_REPLACE, false);
    }
    for (unsigned c = 0; c < 3; c++) {
        plist(PLIST(c));
        for (unsigned n = 0; n < (c == 2 ? 14u : 15u); n++) {
            state(RSW(15 * c + n), POSITIONS);
        }
        if (c == 2) {
            triangle(0, 1, 2);
        }
        end();
    }
    command(call_word(PLIST(2)), MALI_PP_CMD_CALL);
    command(0, MALI_PP_CMD_TILE);
    for (unsigned c = 0; c < 3; c++) {
        command(call_word(PLIST(c)), MALI_PP_CMD_CALL);
    }
    command(call_word(PLIST(0)), MALI_PP_CMD_CALL);
    command(0, MALI_PP_CMD_END);
    histogram(run_job(0xff000000u));
}

int main(void)
{
    printf("rgb565 %04x %04x %04x %04x\n", mali_pp_rgb565(0xff3366cc), mali_pp_rgb565(0xff99331a),
           mali_pp_rgb565(0), mali_pp_rgb565(0xffffffff));
    const float colours[3][4] = {{0.5f, 0.5f, 0.5f, 1}, {-1, 2, NAN, 1}, {0.2f, 0.9f, 0.4f, 1}};
    printf("colour565 %04x %04x %04x\n", mali_pp_colour565(colours[0]), mali_pp_colour565(colours[1]),
           mali_pp_colour565(colours[2]));
    clear_cases();
    quad_cases();
    depth_cases();
    refusals();
    polygon_list_cases();
    cache_case();

    /* Without a log function, a refusal is only counted. */
    start("silent refusal");
    tile_calling(0, 0, UNMAPPED_VA);
    command(0, MALI_PP_CMD_END);
    uint32_t regs[MALI_PP_REGS];
    job(regs, TARGET_VA, 0xff000000u);
    const MaliMemory silent = {NULL, read_va, write_va, NULL};
    stats_line(mali_pp_run(regs, &silent));
    return 0;
}
