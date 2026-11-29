/*
 * Host test of medianav/vm/mali_plbu.c, built with AddressSanitizer. Command lists are written here word by word
 * (encodings of Lima's lima_gpu.h and of the unit's libMali); the GPU's memory is two regions of host memory, the
 * command list and the data (block table, blocks, positions, indices), and an access that does not fit in one of them
 * is unmapped. The frame is 8 x 4 tiles (128 x 64 pixels) in blocks of 2 x 2 tiles: 4 blocks across, 2 down. Each case
 * prints what the model logged, its stats, and each block's polygon list (- for a block never written, l and the
 * chunk's offset in the heap for a link).
 */
#include "mali_plbu.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LIST_VA 0x40000000u
#define DATA_VA 0x40100000u
#define UNMAPPED_VA 0x60000000u
#define TABLE_VA (DATA_VA + 0x0000)
#define BLOCKS_VA (DATA_VA + 0x1000)
#define POSITIONS_VA (DATA_VA + 0x2000)
#define DEST_VA (DATA_VA + 0x3000)
#define INDICES_VA (DATA_VA + 0x4000)
#define RSW_VA 0x40200040u
#define HEAP_VA (DATA_VA + 0x104000) /* past 65537 positions, for the vertex limit of draw_arrays */
#define HEAP_SIZE 0xc000u
#define BLOCKS 8
#define DATA_SIZE (HEAP_VA + HEAP_SIZE - DATA_VA)
#define FILL 0xaa

typedef struct {
    uint32_t va, size;
    uint8_t *data;
} Region;

static Region regions[2];
static uint8_t list[1u << 20];
static uint8_t data[DATA_SIZE];
static unsigned commands;

static uint8_t *find(uint32_t va, uint32_t len)
{
    for (unsigned i = 0; i < 2; i++) {
        Region *r = &regions[i];
        if (va >= r->va && len <= r->size && va - r->va <= r->size - len) {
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

static void put32(uint8_t *p, uint32_t word)
{
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(word >> (8 * i));
    }
}

static uint32_t get32(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint32_t fbits(float f)
{
    uint32_t w;
    memcpy(&w, &f, sizeof(w));
    return w;
}

static void cmd(uint32_t first, uint32_t second)
{
    put32(list + 8 * commands, first);
    put32(list + 8 * commands + 4, second);
    commands++;
}

/* Fresh memory: list empty, data filled, block table pointing at 128-byte blocks. */
static void begin(const char *name)
{
    printf("%s\n", name);
    commands = 0;
    memset(list, 0, sizeof(list));
    memset(data, FILL, sizeof(data));
    for (unsigned i = 0; i < BLOCKS; i++) {
        put32(data + (TABLE_VA - DATA_VA) + 4 * i, BLOCKS_VA + MALI_PLB_BLOCK_SIZE * i);
    }
    regions[0] = (Region){LIST_VA, sizeof(list), list};
    regions[1] = (Region){DATA_VA, sizeof(data), data};
}

static void position(uint32_t base, unsigned n, float x, float y)
{
    uint8_t *p = data + (base - DATA_VA) + 16 * n;
    put32(p, fbits(x));
    put32(p + 4, fbits(y));
    put32(p + 8, fbits(0.5f));
    put32(p + 12, fbits(1.0f));
}

static void index16(unsigned n, unsigned index)
{
    uint8_t *p = data + (INDICES_VA - DATA_VA) + 2 * n;
    p[0] = index & 0xff;
    p[1] = index >> 8;
}

/* Frame setup as the unit's libMali writes it: block step, tiled dimensions, stride, table, viewport, heap. */
static void head_heap(float left, float right, float bottom, float top, uint32_t heap_start, uint32_t heap_end)
{
    cmd(0x00000000, 0x1000010b);
    cmd(0x00010001, 0x1000010c);
    cmd(7u << 24 | 3u << 8, 0x10000109);
    cmd(4, 0x30000000);
    cmd(TABLE_VA, 0x20000000);
    cmd(fbits(left), 0x10000107);
    cmd(fbits(right), 0x10000108);
    cmd(fbits(bottom), 0x10000105);
    cmd(fbits(top), 0x10000106);
    cmd(heap_start, 0x10000103);
    cmd(heap_end, 0x10000104);
}

static void head(float left, float right, float bottom, float top)
{
    head_heap(left, right, bottom, top, HEAP_VA, HEAP_VA + HEAP_SIZE);
}

static void draw_state(uint32_t positions)
{
    cmd(RSW_VA, 0x80000000u | positions >> 4);
    cmd(0, 0x1000010a);
    cmd(0, 0x1000010e);
    cmd(fbits(1.0f), 0x1000010f);
}

static void draw_arrays(unsigned mode, unsigned start, unsigned count)
{
    cmd(count << 24 | start, mode << 16 | count >> 8);
}

static void draw_elements(unsigned mode, unsigned start, unsigned count)
{
    cmd(count << 24 | start, 0x00200000u | mode << 16 | count >> 8);
}

/* The tail of the unit's lists: render state cleared, the 0xa0 and 0xd0 commands, end. */
static void tail(void)
{
    cmd(0, 0x80000000);
    cmd(0x40008240, 0xa0000103);
    cmd(0x40008254, 0xa0000106);
    cmd(0, 0xd0000000);
    cmd(0, 0x50000000);
}

static void print_blocks(void)
{
    for (unsigned b = 0; b < BLOCKS; b++) {
        const uint8_t *p = data + (BLOCKS_VA - DATA_VA) + MALI_PLB_BLOCK_SIZE * b;
        printf("  block %u:", b);
        for (unsigned i = 0; i < MALI_PLB_BLOCK_COMMANDS; i++) {
            uint32_t low = get32(p + 8 * i), high = get32(p + 8 * i + 4);
            if (high == MALI_PLB_CMD_LINK) {
                printf(" l%x", low - HEAP_VA);
                if (low < HEAP_VA || low - HEAP_VA > HEAP_SIZE - MALI_PLB_BLOCK_SIZE) {
                    break;
                }
                p = data + (low - DATA_VA);
                i = (unsigned)-1;
                continue;
            }
            if (low == 0xaaaaaaaau && high == 0xaaaaaaaau) {
                printf(" -");
                break;
            }
            if (high >> 28 == MALI_PLB_CMD_STATE >> 28) {
                printf(" s%08x/%08x", low, (high & 0x0fffffffu) << 4);
                continue;
            }
            switch (high & MALI_PLB_CMD_MASK) {
            case MALI_PLB_CMD_TRIANGLE:
                printf(" t%u,%u,%u", low & 0xffff, low >> 16, high & 0xffff);
                break;
            case MALI_PLB_CMD_END:
                printf(" e");
                break;
            default:
                printf(" ?%08x/%08x", high, low);
            }
            if (high == MALI_PLB_CMD_END) {
                break;
            }
        }
        printf("\n");
    }
}

static void run_mem(const MaliMemory *mem, uint32_t end)
{
    uint32_t regs[MALI_PLBU_REGS] = {0};
    regs[MALI_PLBU_CL_START / 4] = LIST_VA;
    regs[MALI_PLBU_CL_END / 4] = end;
    MaliPlbuStats s = mali_plbu_run(regs, mem);
    printf("  commands %u draws %u triangles %u outside %u culled %u refs %u chunks %u lost %u skipped %u ended %d\n",
           s.commands, s.draws, s.triangles, s.outside, s.culled, s.refs, s.chunks, s.lost, s.skipped, s.ended);
    print_blocks();
}

/* Runs the list up to an end register past its last command, so that the end command ends it. */
static void run(void)
{
    const MaliMemory mem = {NULL, read_va, write_va, log_line};
    run_mem(&mem, LIST_VA + 8 * commands + 8);
}

/* A full-frame quad as a strip, for cases that only change one thing of a draw. */
static void quad_positions(uint32_t base)
{
    position(base, 0, 0, 0);
    position(base, 1, 128, 0);
    position(base, 2, 0, 64);
    position(base, 3, 128, 64);
}

int main(void)
{
    begin("three draws");
    head(0, 128, 0, 64);
    position(POSITIONS_VA, 0, 1, 1);
    position(POSITIONS_VA, 1, 20, 1);
    position(POSITIONS_VA, 2, 1, 20);
    draw_state(POSITIONS_VA);
    cmd(0x00010002, 0x60000000);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    cmd(0x00010001, 0x60000000);
    quad_positions(POSITIONS_VA + 0x100);
    draw_state(POSITIONS_VA + 0x100);
    draw_arrays(MALI_PLBU_MODE_TRIANGLE_STRIP, 0, 4);
    cmd(0x00002400, 0x1000010b);
    draw_state(DEST_VA);
    cmd(DEST_VA, 0x10000100);
    cmd(INDICES_VA, 0x10000101);
    position(DEST_VA, 0, 100, 40);
    position(DEST_VA, 1, 120, 40);
    position(DEST_VA, 2, 120, 60);
    index16(0, 4);
    index16(1, 5);
    index16(2, 6);
    draw_elements(MALI_PLBU_MODE_TRIANGLES, 4, 3);
    cmd(0, 0); /* an empty command, as Lima's parser names it */
    tail();
    run();

    begin("list that ends at its end register and follows a continue");
    head(0, 128, 0, 64);
    cmd(LIST_VA + 0x800, 0xf0000000);
    commands = 0x100;
    quad_positions(POSITIONS_VA);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    {
        const MaliMemory mem = {NULL, read_va, write_va, log_line};
        run_mem(&mem, LIST_VA + 8 * commands);
    }

    begin("viewport clips");
    head(0, 64, 0, 32);
    position(POSITIONS_VA, 0, -50, -50);
    position(POSITIONS_VA, 1, 500, -50);
    position(POSITIONS_VA, 2, -50, 500);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("triangles outside and not finite");
    head(0, 128, 0, 64);
    position(POSITIONS_VA, 0, 200, 10);
    position(POSITIONS_VA, 1, 300, 10);
    position(POSITIONS_VA, 2, 200, 30);
    position(POSITIONS_VA, 3, NAN, 10);
    position(POSITIONS_VA, 4, 10, 10);
    position(POSITIONS_VA, 5, 10, INFINITY);
    position(POSITIONS_VA, 6, 10, 10);
    position(POSITIONS_VA, 7, 20, 10);
    position(POSITIONS_VA, 8, 10, -INFINITY);
    position(POSITIONS_VA, 9, 10, 100);
    position(POSITIONS_VA, 10, 20, 100);
    position(POSITIONS_VA, 11, 10, 120);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 12);
    tail();
    run();

    begin("triangle on the right and bottom edges of the frame");
    head(0, 200, 0, 100);
    position(POSITIONS_VA, 0, 128, 64);
    position(POSITIONS_VA, 1, 140, 64);
    position(POSITIONS_VA, 2, 128, 80);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("lines of 256 vertices, first word zero");
    head(0, 128, 0, 64);
    draw_state(POSITIONS_VA);
    draw_arrays(1, 0, 256);
    tail();
    run();

    /* 20 triangles in block 0: 15 commands in the block, the rest in a heap chunk. Then the same with a heap of one
     * chunk and 40 triangles; a heap with no room; none at all; a heap start off 8 bytes; a heap chunk not mapped. */
    struct {
        const char *name;
        unsigned triangles;
        uint32_t heap_start, heap_end;
        bool heap;
    } full[] = {
        {"full block", 20, HEAP_VA, HEAP_VA + HEAP_SIZE, true},
        {"heap of one chunk", 40, HEAP_VA, HEAP_VA + MALI_PLB_BLOCK_SIZE, true},
        {"heap with no room", 20, HEAP_VA, HEAP_VA + MALI_PLB_BLOCK_SIZE - 8, true},
        {"heap end before its start", 20, HEAP_VA, HEAP_VA - MALI_PLB_BLOCK_SIZE, true},
        {"no heap", 20, 0, 0, false},
        {"heap off 8 bytes", 20, HEAP_VA + 4, HEAP_VA + HEAP_SIZE, true},
        {"heap not mapped", 20, UNMAPPED_VA, UNMAPPED_VA + HEAP_SIZE, true},
    };
    for (unsigned i = 0; i < sizeof(full) / sizeof(full[0]); i++) {
        begin(full[i].name);
        if (full[i].heap) {
            head_heap(0, 128, 0, 64, full[i].heap_start, full[i].heap_end);
        } else {
            cmd(0x00010001, 0x1000010c);
            cmd(7u << 24 | 3u << 8, 0x10000109);
            cmd(4, 0x30000000);
            cmd(TABLE_VA, 0x20000000);
            cmd(fbits(0), 0x10000107);
            cmd(fbits(128), 0x10000108);
            cmd(fbits(0), 0x10000105);
            cmd(fbits(64), 0x10000106);
        }
        for (unsigned n = 0; n < 3 * full[i].triangles; n++) {
            position(POSITIONS_VA, n, 1 + n % 3, 1 + n % 3 * 2);
        }
        draw_state(POSITIONS_VA);
        draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3 * full[i].triangles);
        tail();
        run();
    }

    /* A second draw that needs its state and a triangle in a block holding 14 commands: both go to a chunk, the
     * block's last slot left unused. */
    begin("second draw into a nearly full block");
    head(0, 128, 0, 64);
    for (unsigned n = 0; n < 39; n++) {
        position(POSITIONS_VA, n, 1 + n % 3, 1 + n % 3 * 2);
    }
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 39);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("blocks start empty at each block table");
    head(0, 128, 0, 64);
    quad_positions(POSITIONS_VA);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    cmd(TABLE_VA, 0x20000000);
    tail();
    run();

    struct {
        const char *name;
        uint32_t first, second;
    } unknown[] = {
        {"scissors", 0x00000000, 0x70000000},
        {"unknown register", 0x00000000, 0x10000102},
    };
    for (unsigned i = 0; i < sizeof(unknown) / sizeof(unknown[0]); i++) {
        begin(unknown[i].name);
        head(0, 128, 0, 64);
        cmd(unknown[i].first, unknown[i].second);
        tail();
        run();
    }

    begin("block step too large");
    cmd(0x00000009, 0x1000010c);
    run();

    begin("block step too large down");
    cmd(0x00090000, 0x1000010c);
    run();

    begin("list not mapped");
    {
        uint32_t regs[MALI_PLBU_REGS] = {0};
        regs[MALI_PLBU_CL_START / 4] = UNMAPPED_VA;
        regs[MALI_PLBU_CL_END / 4] = UNMAPPED_VA + 8;
        const MaliMemory mem = {NULL, read_va, write_va, log_line};
        MaliPlbuStats s = mali_plbu_run(regs, &mem);
        printf("  commands %u ended %d\n", s.commands, s.ended);
    }

    begin("no end");
    cmd(LIST_VA, 0xf0000000);
    {
        const MaliMemory mem = {NULL, read_va, write_va, log_line};
        run_mem(&mem, UNMAPPED_VA);
    }

    begin("block table before the block step");
    cmd(TABLE_VA, 0x20000000);
    run();

    begin("block table before the tiled dimensions");
    cmd(0x00010001, 0x1000010c);
    cmd(TABLE_VA, 0x20000000);
    run();

    begin("block table before the block stride");
    cmd(0x00010001, 0x1000010c);
    cmd(7u << 24 | 3u << 8, 0x10000109);
    cmd(TABLE_VA, 0x20000000);
    run();

    begin("block stride disagreeing with the step");
    cmd(0x00010001, 0x1000010c);
    cmd(7u << 24 | 3u << 8, 0x10000109);
    cmd(3, 0x30000000);
    cmd(TABLE_VA, 0x20000000);
    run();

    begin("block table not mapped");
    cmd(0x00010001, 0x1000010c);
    cmd(7u << 24 | 3u << 8, 0x10000109);
    cmd(4, 0x30000000);
    cmd(UNMAPPED_VA, 0x20000000);
    run();

    begin("block not mapped");
    head(0, 128, 0, 64);
    put32(data + (TABLE_VA - DATA_VA) + 4 * 5, UNMAPPED_VA);
    tail();
    run();

    begin("block not mapped for a triangle");
    head(0, 128, 0, 64);
    put32(data + (TABLE_VA - DATA_VA) + 4 * 2, DATA_VA + DATA_SIZE - 8);
    quad_positions(POSITIONS_VA);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("block not mapped for a triangle after its state");
    head(0, 128, 0, 64);
    put32(data + (TABLE_VA - DATA_VA) + 4 * 2, DATA_VA + DATA_SIZE - 16);
    quad_positions(POSITIONS_VA);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("draw before its block table");
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    begin("draw before its whole viewport");
    cmd(0x00010001, 0x1000010c);
    cmd(7u << 24 | 3u << 8, 0x10000109);
    cmd(4, 0x30000000);
    cmd(TABLE_VA, 0x20000000);
    cmd(fbits(0), 0x10000107);
    cmd(fbits(128), 0x10000108);
    quad_positions(POSITIONS_VA);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    /* One triangle of positive area (window coordinates, y down) in block 0, one of negative area in block 1, one of
     * zero area in block 2, drawn culling the positive side (glCullFace(GL_BACK) on the unit), the negative side
     * (GL_FRONT), then both. */
    begin("face culling");
    head(0, 128, 0, 64);
    position(POSITIONS_VA, 0, 1, 1);
    position(POSITIONS_VA, 1, 20, 1);
    position(POSITIONS_VA, 2, 1, 20);
    position(POSITIONS_VA, 3, 40, 1);
    position(POSITIONS_VA, 4, 40, 20);
    position(POSITIONS_VA, 5, 60, 1);
    position(POSITIONS_VA, 6, 70, 1);
    position(POSITIONS_VA, 7, 80, 1);
    position(POSITIONS_VA, 8, 90, 1);
    for (unsigned side = 1; side <= 3; side++) {
        cmd(0x2000 | side << 17, 0x1000010b);
        draw_state(POSITIONS_VA);
        draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 9);
    }
    tail();
    run();

    begin("face culling of a strip");
    head(0, 128, 0, 64);
    quad_positions(POSITIONS_VA);
    cmd(0x22000, 0x1000010b);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLE_STRIP, 0, 4);
    cmd(0x42000, 0x1000010b);
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLE_STRIP, 0, 4);
    tail();
    run();

    begin("draw before its render state");
    head(0, 128, 0, 64);
    draw_arrays(MALI_PLBU_MODE_TRIANGLES, 0, 3);
    tail();
    run();

    struct {
        const char *name;
        uint32_t setup, positions;
        bool indexed;
        uint32_t dest, indices; /* 0: no indexed_dest or indices command */
        unsigned mode, start;
    } refused[] = {
        {"lines", 0x2000, POSITIONS_VA, false, 0, 0, 1, 0},
        {"8-bit indices", 0x2200, POSITIONS_VA, true, DEST_VA, INDICES_VA, MALI_PLBU_MODE_TRIANGLES, 0},
        {"indexed draw before its indices", 0x2400, POSITIONS_VA, true, DEST_VA, 0, MALI_PLBU_MODE_TRIANGLES, 0},
        {"indexed draw before its destination", 0x2400, POSITIONS_VA, true, 0, INDICES_VA,
         MALI_PLBU_MODE_TRIANGLES, 0},
        {"draw_arrays from vertex 3", 0x2000, POSITIONS_VA, false, 0, 0, MALI_PLBU_MODE_TRIANGLES, 3},
        {"positions not on 16 bytes", 0x2400, POSITIONS_VA, true, DEST_VA + 8, INDICES_VA, MALI_PLBU_MODE_TRIANGLES,
         0},
        {"position not mapped", 0x2000, DATA_VA + DATA_SIZE - 32, false, 0, 0, MALI_PLBU_MODE_TRIANGLES, 0},
        {"index not mapped", 0x2400, DEST_VA, true, DEST_VA, UNMAPPED_VA, MALI_PLBU_MODE_TRIANGLES, 0},
        {"index below the start", 0x2400, DEST_VA, true, DEST_VA, INDICES_VA, MALI_PLBU_MODE_TRIANGLES, 5},
    };
    for (unsigned i = 0; i < sizeof(refused) / sizeof(refused[0]); i++) {
        begin(refused[i].name);
        head(0, 128, 0, 64);
        quad_positions(POSITIONS_VA);
        quad_positions(DEST_VA);
        index16(0, 0);
        index16(1, 1);
        index16(2, 2);
        cmd(refused[i].setup, 0x1000010b);
        draw_state(refused[i].positions);
        if (refused[i].dest) {
            cmd(refused[i].dest, 0x10000100);
        }
        if (refused[i].indices) {
            cmd(refused[i].indices, 0x10000101);
        }
        if (refused[i].indexed) {
            draw_elements(refused[i].mode, refused[i].start, 3);
        } else {
            draw_arrays(refused[i].mode, refused[i].start, 3);
        }
        tail();
        run();
    }

    begin("draw_arrays past the vertex limit");
    head(0, 128, 0, 64);
    for (unsigned n = 0; n <= MALI_PLB_MAX_VERTEX + 1; n++) {
        position(POSITIONS_VA, n, 200, 200);
    }
    draw_state(POSITIONS_VA);
    draw_arrays(MALI_PLBU_MODE_TRIANGLE_STRIP, 0, MALI_PLB_MAX_VERTEX + 2);
    tail();
    run();

    begin("no log callback");
    cmd(0, 0x70000000);
    {
        const MaliMemory mem = {NULL, read_va, write_va, NULL};
        run_mem(&mem, LIST_VA + 8 * commands);
    }
    return 0;
}
