/*
 * Host test of medianav/vm/mali_gp.c, built with AddressSanitizer. Shaders are written here field by field (bit
 * positions of Lima's gpir_codegen_instr); the GPU's memory is two regions of host memory, the command list and the
 * data (shader, uniforms, descriptors, streams), and an access that does not fit in one of them is unmapped. Each case
 * prints what it found and the lines the model logged, for test_medianav_mali.py to compare.
 */
#include "mali_gp.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Instruction fields: bit position and width. */
#define MUL0_SRC0 0, 5
#define MUL0_SRC1 5, 5
#define MUL1_SRC0 10, 5
#define MUL1_SRC1 15, 5
#define MUL0_NEG 20, 1
#define ACC0_SRC0 22, 5
#define ACC0_SRC1 27, 5
#define ACC1_SRC0 32, 5
#define ACC1_SRC1 37, 5
#define ACC0_SRC0_NEG 42, 1
#define ACC0_SRC1_NEG 43, 1
#define ACC1_SRC1_NEG 45, 1
#define LOAD_ADDR 46, 9
#define LOAD_OFFSET 55, 3
#define REGISTER0_ADDR 58, 4
#define REGISTER0_ATTRIBUTE 62, 1
#define REGISTER1_ADDR 63, 4
#define STORE0_TEMPORARY 67, 1
#define BRANCH 69, 1
#define STORE0_X 71, 3
#define STORE0_Y 74, 3
#define STORE1_Z 77, 3
#define STORE1_W 80, 3
#define ACC_OP 83, 3
#define COMPLEX_OP 86, 4
#define STORE0_ADDR 90, 4
#define STORE0_VARYING 94, 1
#define STORE1_ADDR 95, 4
#define STORE1_VARYING 99, 1
#define MUL_OP 100, 3
#define PASS_OP 103, 3
#define COMPLEX_SRC 106, 5
#define PASS_SRC 111, 5

/* Sources and unit codes (codegen.h). */
enum { A_X = 0, A_Y, A_Z, A_W, R_X, R_Y, R_Z, R_W, UNKNOWN_0, L_X = 12, L_Y, L_Z, L_W };
enum { P1_ACC0 = 16, P1_ACC1, P1_MUL0, P1_MUL1, P1_PASS, UNUSED, IDENT, P2_PASS, P2_ACC0, P2_ACC1, P2_MUL0, P2_MUL1 };
enum { P1_A_X = 28, P1_A_Y, P1_A_Z, P1_A_W };
enum { S_ACC0 = 0, S_ACC1, S_MUL0, S_MUL1, S_PASS, S_UNKNOWN, S_COMPLEX, S_NONE };

#define LIST_VA 0x40000000u
#define DATA_VA 0x40100000u
#define UNMAPPED_VA 0x60000000u
#define SHADER_VA (DATA_VA + 0x0000)
#define UNIFORMS_VA (DATA_VA + 0x2000)
#define DESCRIPTORS_VA (DATA_VA + 0x3000)
#define STREAM0_VA (DATA_VA + 0x4000)
#define STREAM1_VA (DATA_VA + 0x4100)
#define POSITION_VA (DATA_VA + 0x5000)
#define VARYING_VA (DATA_VA + 0x5100)
#define FILL 0xaa

typedef struct {
    uint32_t va, size;
    uint8_t *data;
} Region;

static Region regions[2];
static uint8_t list[1u << 20];
static uint8_t data[0x6000];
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

static const MaliMemory memory = {NULL, read_va, write_va, log_line};

/* Shader under construction. */
static uint8_t code[16 * 16];
static unsigned count;

static void set(unsigned pos, unsigned width, unsigned value)
{
    uint8_t *instr = code + 16 * (count - 1);
    for (unsigned i = 0; i < width; i++) {
        unsigned bit = pos + i;
        instr[bit / 8] = (uint8_t)((instr[bit / 8] & ~(1u << (bit % 8))) | ((value >> i) & 1u) << (bit % 8));
    }
}

/* Starts an instruction that does nothing: every source unused, no store, register 0 on attribute 0. */
static void instr(void)
{
    count++;
    memset(code + 16 * (count - 1), 0, 16);
    unsigned unused[][2] = {{MUL0_SRC0}, {MUL0_SRC1}, {MUL1_SRC0}, {MUL1_SRC1}, {ACC0_SRC0}, {ACC0_SRC1},
                            {ACC1_SRC0}, {ACC1_SRC1}, {COMPLEX_SRC}, {PASS_SRC}};
    for (unsigned i = 0; i < sizeof(unused) / sizeof(unused[0]); i++) {
        set(unused[i][0], unused[i][1], UNUSED);
    }
    set(STORE0_X, S_NONE);
    set(STORE0_Y, S_NONE);
    set(STORE1_Z, S_NONE);
    set(STORE1_W, S_NONE);
    set(LOAD_OFFSET, 7);
    set(REGISTER0_ATTRIBUTE, 1);
}

/* acc i moves src (add src, -0) */
static void acc_mov(unsigned i, unsigned src)
{
    set(i ? 32 : 22, 5, src);
    set(i ? 37 : 27, 5, IDENT);
    set(i ? 45 : 43, 1, 1);
}

/* mul i moves src (src times 1) */
static void mul_mov(unsigned i, unsigned src)
{
    set(i ? 10 : 0, 5, src);
    set(i ? 15 : 5, 5, IDENT);
}

/* The four units' results to varying v: x and y from store 0, z and w from store 1. */
static void store_varying(unsigned v, unsigned x, unsigned y, unsigned z, unsigned w)
{
    set(STORE0_X, x);
    set(STORE0_Y, y);
    set(STORE1_Z, z);
    set(STORE1_W, w);
    set(STORE0_ADDR, v);
    set(STORE1_ADDR, v);
    set(STORE0_VARYING, 1);
    set(STORE1_VARYING, 1);
}

static const float attributes[2][4] = {{2.0f, 3.0f, 5.0f, 4.0f}, {7.0f, 11.0f, 13.0f, 17.0f}};
static const float uniforms[2][4] = {{10.0f, 20.0f, 0.5f, 0.0f}, {-1.0f, 0.1f, 0.0f, 0.0f}};

static void shader(const char *name)
{
    printf("%s\n", name);
    count = 0;
}

static void run(void)
{
    float varyings[MALI_GP_VARYINGS][4] = {{0}};
    if (mali_gp_shader_run(code, count, attributes, 2, uniforms, 2, varyings, &memory)) {
        for (unsigned v = 0; v < 3; v++) {
            printf("%s v%u %g %g %g %g", v ? "" : " ", v, varyings[v][0], varyings[v][1], varyings[v][2],
                   varyings[v][3]);
        }
        printf("\n");
    }
}

static void shaders(void)
{
    /* acc add with negated sources, mul with a negated product, a uniform load, moves through the identity. */
    shader("units");
    instr();
    set(ACC0_SRC0, A_X);
    set(ACC0_SRC1, L_X);
    set(ACC0_SRC0_NEG, 1);
    set(ACC1_SRC0, A_Y);
    set(ACC1_SRC1, L_Y);
    set(ACC1_SRC1_NEG, 1);
    set(MUL0_SRC0, A_Z);
    set(MUL0_SRC1, L_Z);
    set(MUL0_NEG, 1);
    mul_mov(1, A_W);
    store_varying(0, S_ACC0, S_ACC1, S_MUL0, S_MUL1);
    run();

    /* Results one and two instructions back, the identity as a first source (previous complex), register 0 of the
     * previous instruction (attribute 1 there, attribute 0 here). */
    shader("history");
    instr();
    acc_mov(0, A_X);
    acc_mov(1, A_Y);
    mul_mov(0, A_Z);
    mul_mov(1, A_W);
    set(PASS_OP, 2);
    set(PASS_SRC, A_Z);
    set(COMPLEX_OP, 9);
    set(COMPLEX_SRC, A_W);
    instr();
    set(REGISTER0_ADDR, 1);
    acc_mov(0, P1_ACC0);
    acc_mov(1, P1_ACC1);
    mul_mov(0, P1_MUL0);
    mul_mov(1, P1_MUL1);
    set(PASS_OP, 2);
    set(PASS_SRC, P1_PASS);
    set(COMPLEX_OP, 9);
    set(COMPLEX_SRC, IDENT);
    store_varying(0, S_ACC0, S_ACC1, S_MUL0, S_MUL1);
    instr();
    acc_mov(0, P2_ACC0);
    acc_mov(1, P2_ACC1);
    mul_mov(0, P2_MUL0);
    mul_mov(1, P2_MUL1);
    set(PASS_OP, 2);
    set(PASS_SRC, P1_A_Z);
    set(COMPLEX_OP, 9);
    set(COMPLEX_SRC, IDENT);
    store_varying(1, S_ACC0, S_ACC1, S_MUL0, S_MUL1);
    instr();
    acc_mov(0, P2_PASS);
    acc_mov(1, P1_PASS);
    mul_mov(0, IDENT);
    store_varying(2, S_ACC0, S_ACC1, S_MUL0, S_NONE);
    run();

    /* Attribute 1 stored to register 3, read back through register 1 and through register 0. */
    shader("registers");
    instr();
    set(REGISTER0_ADDR, 1);
    acc_mov(0, A_X);
    acc_mov(1, A_Y);
    mul_mov(0, A_Z);
    mul_mov(1, A_W);
    set(STORE0_X, S_ACC0);
    set(STORE0_Y, S_ACC1);
    set(STORE1_Z, S_MUL0);
    set(STORE1_W, S_MUL1);
    set(STORE0_ADDR, 3);
    set(STORE1_ADDR, 3);
    instr();
    set(REGISTER1_ADDR, 3);
    set(REGISTER0_ATTRIBUTE, 0);
    set(REGISTER0_ADDR, 3);
    acc_mov(0, R_W);
    acc_mov(1, A_Z);
    mul_mov(0, R_X);
    set(PASS_OP, 2);
    set(PASS_SRC, A_Y);
    store_varying(0, S_ACC0, S_ACC1, S_MUL0, S_PASS);
    run();

    /* 1 / w (w = 4) as the unit's library computes it, then clamped to uniform 1 (-1 to 0.1). */
    shader("reciprocal");
    instr();
    set(MUL_OP, 3);
    set(MUL0_SRC0, A_W);
    set(MUL0_SRC1, A_W);
    set(COMPLEX_OP, 5);
    set(COMPLEX_SRC, A_W);
    instr();
    set(MUL_OP, 1);
    set(MUL0_SRC0, IDENT);
    set(MUL0_SRC1, P1_MUL0);
    set(MUL1_SRC0, IDENT);
    set(MUL1_SRC1, A_W);
    instr();
    set(LOAD_ADDR, 1);
    set(PASS_OP, 6);
    set(PASS_SRC, P1_MUL0);
    acc_mov(0, P1_MUL0);
    store_varying(0, S_ACC0, S_PASS, S_NONE, S_NONE);
    run();
}

/* One instruction that moves attribute 0's x to v0.x, with a field changed to something the model refuses; run()
 * once the case's other fields are set. */
static void refused(const char *name, unsigned pos, unsigned width, unsigned value)
{
    shader(name);
    instr();
    acc_mov(0, A_X);
    store_varying(0, S_ACC0, S_NONE, S_NONE, S_NONE);
    set(pos, width, value);
}

static void refusals(void)
{
    refused("acc floor", ACC_OP, 1);
    run();
    refused("mul select", MUL_OP, 4);
    run();
    refused("pass preexp2", PASS_SRC, A_X);
    set(PASS_OP, 4);
    run();
    refused("complex exp2", COMPLEX_SRC, A_X);
    set(COMPLEX_OP, 2);
    run();
    refused("branch", BRANCH, 1);
    run();
    refused("temporary store", STORE0_TEMPORARY, 1);
    run();
    refused("store of the unknown unit", STORE0_Y, S_UNKNOWN);
    run();
    refused("unknown source", ACC0_SRC0, UNKNOWN_0);
    run();
    refused("load offset", ACC0_SRC1, L_X);
    set(LOAD_OFFSET, 1);
    run();
    refused("uniform past the count", ACC0_SRC1, L_X);
    set(LOAD_ADDR, 2);
    run();
    refused("attribute past the count", REGISTER0_ADDR, 2);
    run();

    /* Without a log callback the shader is still refused, silently. */
    refused("no log callback", BRANCH, 1);
    float varyings[MALI_GP_VARYINGS][4];
    const MaliMemory quiet = {NULL, read_va, write_va, NULL};
    printf("  run %d\n", mali_gp_shader_run(code, count, attributes, 2, uniforms, 2, varyings, &quiet));

    /* complex2's product stored, then read by an acc in the next instruction, then two instructions later. */
    shader("complex2 stored");
    instr();
    set(MUL_OP, 3);
    set(MUL0_SRC0, A_W);
    set(MUL0_SRC1, A_W);
    store_varying(0, S_MUL0, S_NONE, S_NONE, S_NONE);
    run();
    shader("complex2 read by an acc");
    instr();
    set(MUL_OP, 3);
    set(MUL0_SRC0, A_W);
    set(MUL0_SRC1, A_W);
    instr();
    acc_mov(0, P1_MUL0);
    run();
    shader("complex2 read two instructions later");
    instr();
    set(MUL_OP, 3);
    set(MUL0_SRC0, A_W);
    set(MUL0_SRC1, A_W);
    instr();
    instr();
    acc_mov(0, P2_MUL0);
    run();
}

/* Command list and data of a draw: shader "units" style moves of both attributes to both varyings. */
static void command(uint32_t first, uint32_t second)
{
    uint8_t *p = list + 8 * commands++;
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(first >> (8 * i));
        p[4 + i] = (uint8_t)(second >> (8 * i));
    }
}

static void put32(uint32_t va, uint32_t value)
{
    uint8_t *p = find(va, 4);
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(value >> (8 * i));
    }
}

static void put_float(uint32_t va, float f)
{
    uint32_t word;
    memcpy(&word, &f, sizeof(word));
    put32(va, word);
}

static void descriptor(unsigned index, uint32_t va, uint32_t stride, uint32_t type, uint32_t components)
{
    put32(DESCRIPTORS_VA + 8 * index, va);
    put32(DESCRIPTORS_VA + 8 * index + 4, stride << 11 | type << 2 | (components - 1));
}

/* A job of two draws of 3 vertices: stream 0 floats x2 (stride 8), stream 1 16.16 x3 (stride 12); v0 is the position
 * (a0.x, a0.y, a0.z = 0, a0.w = 1), v1 floats x2 (a1.x, a1.z) with stride 12. The second draw comes after a 0x70
 * command, a semaphore and a continue. */
static void start(const char *name)
{
    printf("%s\n", name);
    memset(list, 0, sizeof(list));
    memset(data, FILL, sizeof(data));
    commands = 0;
    regions[0] = (Region){LIST_VA, sizeof(list), list};
    regions[1] = (Region){DATA_VA, sizeof(data), data};

    count = 0;
    instr();
    acc_mov(0, A_X);
    acc_mov(1, A_Y);
    mul_mov(0, A_Z);
    mul_mov(1, A_W);
    store_varying(0, S_ACC0, S_ACC1, S_MUL0, S_MUL1);
    instr();
    set(REGISTER0_ADDR, 1);
    acc_mov(0, A_X);
    acc_mov(1, A_Z);
    set(STORE0_X, S_ACC0);
    set(STORE0_Y, S_ACC1);
    set(STORE0_ADDR, 1);
    set(STORE0_VARYING, 1);
    memcpy(data, code, 16 * count);
    for (unsigned v = 0; v < 3; v++) {
        put_float(STREAM0_VA + 8 * v, (float)v);
        put_float(STREAM0_VA + 8 * v + 4, 10.0f + v);
        put32(STREAM1_VA + 12 * v, (uint32_t)(int32_t)(-65536 * (int32_t)v - 32768));
        put32(STREAM1_VA + 12 * v + 4, 0);
        put32(STREAM1_VA + 12 * v + 8, 0x18000u * v);
    }
    put_float(UNIFORMS_VA, 1.0f);
    descriptor(0, STREAM0_VA, 8, MALI_GP_TYPE_FLOAT, 2);
    descriptor(1, STREAM1_VA, 12, MALI_GP_TYPE_FIXED, 3);
    descriptor(16, POSITION_VA, 16, MALI_GP_TYPE_POSITION, 1);
    descriptor(17, VARYING_VA, 12, MALI_GP_TYPE_FLOAT, 2);

    command(SHADER_VA, 0x40000000u | (16 * count) << 12);
    command(0x00401800u, 0x10000040u);
    command(0x01000100u, 0x10000042u); /* 2 attributes, 2 varyings */
    command(UNIFORMS_VA, 0x30000000u | 16u << 12);
    command(DESCRIPTORS_VA, 0x20000000u | 32u << 17);
    command(3, 0x10000041u);
    command(0x03000000u, 0); /* draw of 3 vertices */
    command(0x40000040u, 0x70000000u);
    command(0x00018000u, 0x50000000u);
    command(LIST_VA + 0x100, 0xf0000000u);
    commands = 0x100 / 8;
    command(0, 0x60000000u);
    command(0, 0);           /* empty */
    command(0x03000001u, 0); /* indexed draw of 3 vertices */
}

static uint32_t end_va(void)
{
    return LIST_VA + 8 * commands;
}

static void report(MaliGpStats stats)
{
    printf("  commands %u draws %u vertices %u skipped %u ended %d\n", stats.commands, stats.draws, stats.vertices,
           stats.skipped, stats.ended);
    printf("  position");
    for (unsigned i = 0; i < 4 * 4 + 1; i++) {
        const uint8_t *p = data + (POSITION_VA - DATA_VA) + 4 * i;
        uint32_t word = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
        float f;
        memcpy(&f, &word, sizeof(f));
        if (word == 0xaaaaaaaau) {
            printf(" -");
        } else {
            printf(" %g", f);
        }
    }
    printf("\n  varying");
    for (unsigned i = 0; i < 3 * 3 + 1; i++) {
        const uint8_t *p = data + (VARYING_VA - DATA_VA) + 4 * i;
        uint32_t word = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
        float f;
        memcpy(&f, &word, sizeof(f));
        if (word == 0xaaaaaaaau) {
            printf(" -");
        } else {
            printf(" %g", f);
        }
    }
    printf("\n");
}

static MaliGpStats run_list(void)
{
    uint32_t regs[MALI_GP_REGS] = {LIST_VA, end_va()};
    return mali_gp_run_vs(regs, &memory);
}

static void lists(void)
{
    start("two draws");
    report(run_list());

    /* Stream 1 as three shorts, then as three bytes standing for 0 to 1; the varying in 16-bit floats: 1.0 (3c00),
     * the largest finite 65504 (7bff), past it infinity (7c00), 2^-24 (0001) and 1/3 rounded (3555). */
    start("shorts");
    for (unsigned v = 0; v < 3; v++) {
        put32(STREAM1_VA + 12 * v, (uint32_t)(uint16_t)(int16_t)(100 - 300 * (int)v) | 7u << 16);
        put32(STREAM1_VA + 12 * v + 4, 32767u - v);
    }
    descriptor(1, STREAM1_VA, 12, MALI_GP_TYPE_SHORT, 3);
    report(run_list());

    start("bytes from 0 to 1");
    for (unsigned v = 0; v < 3; v++) {
        put32(STREAM1_VA + 4 * v, (v * 51u) | 0x12u << 8 | (255u - 51 * v) << 16);
    }
    descriptor(1, STREAM1_VA, 4, MALI_GP_TYPE_UBYTE_NORM, 3);
    report(run_list());

    start("bytes with 8 fractional bits");
    for (unsigned v = 0; v < 3; v++) {
        put32(STREAM1_VA + 4 * v, (v * 51u) | 0x12u << 8 | (255u - 51 * v) << 16);
    }
    descriptor(1, STREAM1_VA, 4, MALI_GP_TYPE_UBYTE_FIXED, 3);
    report(run_list());

    start("varying in 16-bit floats");
    const float wide[3][2] = {{1.0f, 65504.0f}, {-65536.0f, 0x1p-24f}, {1.0f / 3.0f, NAN}};
    for (unsigned v = 0; v < 3; v++) {
        put_float(STREAM1_VA + 12 * v, wide[v][0]);
        put_float(STREAM1_VA + 12 * v + 8, wide[v][1]);
    }
    descriptor(1, STREAM1_VA, 12, MALI_GP_TYPE_FLOAT, 3);
    descriptor(17, VARYING_VA, 4, MALI_GP_TYPE_HALF, 2);
    run_list();
    printf("  halves");
    for (unsigned i = 0; i < 6; i++) {
        const uint8_t *p = data + (VARYING_VA - DATA_VA) + 2 * i;
        printf(" %04x", p[0] | p[1] << 8);
    }
    printf("\n");

    start("draw before its setup");
    commands = 0;
    command(0x03000000u, 0);
    report(run_list());

    start("unknown command");
    commands = 0;
    command(DESCRIPTORS_VA, 0x20000008u | 2u << 17);
    command(0x03000000u, 0);
    report(run_list());

    start("list not mapped");
    uint32_t regs[MALI_GP_REGS] = {UNMAPPED_VA, UNMAPPED_VA + 8};
    report(mali_gp_run_vs(regs, &memory));

    start("no end");
    commands = 0;
    command(LIST_VA, 0xf0000000u);
    regs[0] = LIST_VA;
    regs[1] = LIST_VA + 8;
    report(mali_gp_run_vs(regs, &memory));

    start("attribute of an unread type");
    descriptor(1, STREAM1_VA, 12, 0x003, 3);
    report(run_list());

    start("varying of an unwritten type");
    descriptor(17, VARYING_VA, 12, 0x004, 2);
    report(run_list());

    start("too many attributes");
    put32(LIST_VA + 2 * 8, 0x10000100u); /* 17 attributes, 2 varyings */
    report(run_list());

    start("too few descriptors");
    put32(LIST_VA + 4 * 8 + 4, 0x20000000u | 16u << 17);
    report(run_list());

    start("descriptor not mapped");
    put32(LIST_VA + 4 * 8, UNMAPPED_VA);
    report(run_list());

    start("attribute not mapped");
    descriptor(1, STREAM1_VA, 0x2000, MALI_GP_TYPE_FIXED, 3);
    report(run_list());

    start("varying not mapped");
    descriptor(17, VARYING_VA, 0x1000, MALI_GP_TYPE_FLOAT, 2);
    report(run_list());

    start("shader not mapped");
    put32(LIST_VA, UNMAPPED_VA);
    report(run_list());

    start("shader of no instruction");
    put32(LIST_VA + 4, 0x40000000u);
    report(run_list());

    start("uniforms not mapped");
    put32(LIST_VA + 3 * 8, UNMAPPED_VA);
    report(run_list());

    start("shader that the model refuses");
    count = 1; /* the first instruction of the draws' shader, mul 0 now reading the unknown source */
    set(MUL0_SRC1, UNKNOWN_0);
    memcpy(data, code, 16);
    report(run_list());
}

int main(void)
{
    regions[0] = (Region){LIST_VA, sizeof(list), list};
    regions[1] = (Region){DATA_VA, sizeof(data), data};
    shaders();
    refusals();
    lists();
    return 0;
}
