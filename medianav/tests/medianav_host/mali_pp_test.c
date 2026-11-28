/*
 * Host test of medianav/vm/mali_pp.c, built with AddressSanitizer. The GPU's memory is a few regions of host memory;
 * an access that does not fit in one of them is unmapped. Each case prints the job's stats, the lines it logged and
 * what it found in the target, for test_medianav_mali.py to compare.
 */
#include "mali_pp.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LIST_VA 0x40000000u
#define TARGET_VA 0x40200000u
#define UNMAPPED_VA 0x60000000u
/* A frame of 3 x 2 tiles in a target with a spare line of bytes after it. */
#define WIDTH 48
#define HEIGHT 32
#define PITCH (WIDTH * 2)
#define TARGET_SIZE (PITCH * HEIGHT + PITCH)
#define FILL 0xaa

typedef struct {
    uint32_t va, size;
    uint8_t *data;
} Region;

static Region regions[2];

static uint8_t *find(uint32_t va, uint32_t len)
{
    for (unsigned i = 0; i < 2; i++) {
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

static const MaliPpMemory memory = {NULL, read_va, write_va, log_line};

static uint8_t list[1u << 20];
static uint8_t target[TARGET_SIZE];
static unsigned commands;

static void command(uint32_t low, uint32_t high)
{
    uint8_t *p = list + 8 * commands++;
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(low >> (8 * i));
        p[4 + i] = (uint8_t)(high >> (8 * i));
    }
}

static void tile(unsigned x, unsigned y)
{
    command(0, MALI_PP_CMD_TILE | x | y << 8);
    command(0xe8004c82u, MALI_PP_CMD_CALL);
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
    commands = 0;
    regions[0] = (Region){LIST_VA, sizeof(list), list};
    regions[1] = (Region){TARGET_VA, sizeof(target), target};
}

/* Prints the stats, then which tiles hold the pixel, which still hold the fill, and whether the spare line is intact. */
static void report(MaliPpStats stats, uint16_t pixel)
{
    printf("  tiles %u calls %u ended %d\n", stats.tiles, stats.calls, stats.ended);
    char map[2][4] = {"???", "???"};
    for (unsigned y = 0; y < HEIGHT / MALI_PP_TILE; y++) {
        for (unsigned x = 0; x < WIDTH / MALI_PP_TILE; x++) {
            bool all_pixel = true, all_fill = true;
            for (unsigned row = 0; row < MALI_PP_TILE; row++) {
                for (unsigned col = 0; col < MALI_PP_TILE; col++) {
                    const uint8_t *p = target + (y * MALI_PP_TILE + row) * PITCH + (x * MALI_PP_TILE + col) * 2;
                    all_pixel &= p[0] == (pixel & 0xff) && p[1] == pixel >> 8;
                    all_fill &= p[0] == FILL && p[1] == FILL;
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

int main(void)
{
    uint32_t regs[MALI_PP_REGS];
    printf("rgb565 %04x %04x %04x %04x\n", mali_pp_rgb565(0xff3366cc), mali_pp_rgb565(0xff99331a),
           mali_pp_rgb565(0), mali_pp_rgb565(0xffffffff));

    /* Five of the six tiles, in the order of a render list, then the end: the sixth stays as it was. */
    start("five tiles");
    tile(0, 0);
    tile(1, 0);
    tile(1, 1);
    tile(0, 1);
    tile(2, 0);
    command(0, MALI_PP_CMD_END);
    job(regs, TARGET_VA, 0xff3366cc);
    report(mali_pp_run(regs, &memory), 0xcb26);

    start("unknown command");
    tile(0, 0);
    command(0x5678, 0x12345678);
    command(0, MALI_PP_CMD_END);
    job(regs, TARGET_VA, 0xff3366cc);
    report(mali_pp_run(regs, &memory), 0xcb26);

    start("render list not mapped");
    job(regs, TARGET_VA, 0xff3366cc);
    regs[MALI_PP_FRAME_RENDER_LIST / 4] = UNMAPPED_VA;
    report(mali_pp_run(regs, &memory), 0xcb26);

    /* Unit 1 is a colour unit in another pixel format, unit 2 a depth unit: both logged, unit 0 still written. */
    start("other units");
    tile(2, 1);
    command(0, MALI_PP_CMD_END);
    job(regs, TARGET_VA, 0xff99331a);
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_TYPE) / 4] = MALI_PP_WB_COLOUR;
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_ADDRESS) / 4] = TARGET_VA;
    regs[(MALI_PP_WB_BASE(1) + MALI_PP_WB_PIXEL_FORMAT) / 4] = 3;
    regs[(MALI_PP_WB_BASE(2) + MALI_PP_WB_TYPE) / 4] = 1;
    report(mali_pp_run(regs, &memory), 0x1993);

    /* The target's last line is past the region: the tile is left out, its other lines are written. */
    start("target not mapped");
    tile(0, 0);
    tile(0, 1);
    command(0, MALI_PP_CMD_END);
    job(regs, TARGET_VA, 0xff3366cc);
    regions[1].size = PITCH * (HEIGHT - 1);
    report(mali_pp_run(regs, &memory), 0xcb26);
    regions[1].size = sizeof(target);

    start("target elsewhere");
    tile(0, 0);
    command(0, MALI_PP_CMD_END);
    job(regs, UNMAPPED_VA, 0xff3366cc);
    report(mali_pp_run(regs, &memory), 0xcb26);

    start("no end");
    while (commands < MALI_PP_MAX_COMMANDS) {
        command(0xe8004c82u, MALI_PP_CMD_CALL);
    }
    job(regs, TARGET_VA, 0xff3366cc);
    report(mali_pp_run(regs, &memory), 0xcb26);
    return 0;
}
