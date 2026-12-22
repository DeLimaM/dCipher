/*
 * Host test of medianav/vm/mali_fs.c, built with AddressSanitizer. Fragment shaders are written here field by field
 * (bit positions of Lima's ir/pp/codegen.h), with their render state, uniforms and textures, in one region of host
 * memory; an access outside it is unmapped. Each case prints what it found, for test_medianav_mali.py to compare.
 */
#include "mali_fs.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define BASE_VA 0x40000000u
#define SHADER_VA (BASE_VA + 0x0000)
#define UTABLE_VA (BASE_VA + 0x1000)
#define UDATA_VA (BASE_VA + 0x1100)
#define TTABLE_VA (BASE_VA + 0x2000)
#define DESC_VA (BASE_VA + 0x2100)
#define TEXELS_VA (BASE_VA + 0x4000)
#define REGION_SIZE 0x10000u
#define UNMAPPED_VA 0x60000000u

enum { VARYING, SAMPLER, UNIFORM, VEC4_MUL, FLOAT_MUL, VEC4_ACC, FLOAT_ACC, COMBINE, TEMP_WRITE, BRANCH, CONST0 };
static const unsigned field_bits[] = {34, 62, 41, 43, 30, 44, 31, 30, 41, 73, 64, 64};
enum { R_CONST0 = 12, R_TEXTURE = 14, R_UNIFORM = 15 };
/* Scalar register of component c (0 x to 3 w) of vec4 register r. */
#define SCALAR(r, c) ((r) << 2 | (c))
#define XYZW 0xe4
#define WZYX 0x1b

static uint8_t memory_bytes[REGION_SIZE];
static uint32_t region_size = REGION_SIZE;

static uint8_t *find(uint32_t va, uint32_t len)
{
    if (va >= BASE_VA && len <= region_size && va - BASE_VA <= region_size - len) {
        return memory_bytes + (va - BASE_VA);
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
    (void)va;
    (void)buf;
    (void)len;
    return false;
}

static const MaliMemory memory = {NULL, read_va, write_va, NULL};

static void put32(uint32_t va, uint32_t value)
{
    uint8_t *p = memory_bytes + (va - BASE_VA);
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(value >> (8 * i));
    }
}

static void set_bits(uint32_t *w, unsigned offset, unsigned n, uint64_t value)
{
    for (unsigned i = 0; i < n; i++) {
        unsigned b = offset + i;
        w[b / 32] = (w[b / 32] & ~(1u << (b % 32))) | (uint32_t)((value >> i) & 1) << (b % 32);
    }
}

/* An instruction under construction: fields are added in their codegen order. */
typedef struct {
    uint32_t w[31];
    unsigned fields, next;
} Ins;

static Ins *begin(Ins *in)
{
    memset(in, 0, sizeof(*in));
    in->next = 32;
    return in;
}

static unsigned field(Ins *in, unsigned f)
{
    unsigned at = in->next;
    in->fields |= 1u << f;
    in->next += field_bits[f];
    return at;
}

static void varying(Ins *in, unsigned perspective, unsigned type, unsigned alignment, unsigned offset_vector,
                    unsigned index, unsigned dest, unsigned mask)
{
    unsigned at = field(in, VARYING);
    set_bits(in->w, at, 2, perspective);
    set_bits(in->w, at + 2, 2, type);
    set_bits(in->w, at + 5, 2, alignment);
    set_bits(in->w, at + 10, 4, offset_vector);
    set_bits(in->w, at + 18, 6, index);
    set_bits(in->w, at + 24, 4, dest);
    set_bits(in->w, at + 28, 4, mask);
}

/* flags: bit 0 explicit LOD, bit 1 LOD bias, bit 2 offset. */
static void sampler(Ins *in, unsigned type, unsigned index, unsigned flags)
{
    unsigned at = field(in, SAMPLER);
    set_bits(in->w, at + 17, 1, flags & 1);
    set_bits(in->w, at + 18, 1, flags >> 1 & 1);
    set_bits(in->w, at + 24, 5, type);
    set_bits(in->w, at + 29, 1, flags >> 2 & 1);
    set_bits(in->w, at + 30, 12, index);
}

static void uniform(Ins *in, unsigned source, unsigned alignment, unsigned offset_en, unsigned index)
{
    unsigned at = field(in, UNIFORM);
    set_bits(in->w, at, 2, source);
    set_bits(in->w, at + 10, 2, alignment);
    set_bits(in->w, at + 24, 1, offset_en);
    set_bits(in->w, at + 25, 16, index);
}

typedef struct {
    unsigned reg, swizzle, absolute, negate;
} Src;

static void vec_op(Ins *in, unsigned f, unsigned op, Src a, Src b, unsigned dest, unsigned mask, unsigned modifier,
                   unsigned mul_in)
{
    unsigned at = field(in, f);
    const Src args[2] = {a, b};
    for (unsigned i = 0; i < 2; i++) {
        set_bits(in->w, at + 14 * i, 4, args[i].reg);
        set_bits(in->w, at + 14 * i + 4, 8, args[i].swizzle);
        set_bits(in->w, at + 14 * i + 12, 1, args[i].absolute);
        set_bits(in->w, at + 14 * i + 13, 1, args[i].negate);
    }
    set_bits(in->w, at + 28, 4, dest);
    set_bits(in->w, at + 32, 4, mask);
    set_bits(in->w, at + 36, 2, modifier);
    set_bits(in->w, at + 38, 5, op);
    if (f == VEC4_ACC) {
        set_bits(in->w, at + 43, 1, mul_in);
    }
}

static void mul(Ins *in, Src a, Src b, unsigned dest, unsigned mask)
{
    vec_op(in, VEC4_MUL, 0, a, b, dest, mask, 0, 0);
}

static void mov(Ins *in, Src a, unsigned dest, unsigned mask)
{
    vec_op(in, VEC4_ACC, 0x1f, a, (Src){0, XYZW, 0, 0}, dest, mask, 0, 0);
}

typedef struct {
    unsigned op, modifier, mul_in, output;
} ScalarFlags;
static const ScalarFlags SCALAR_MOV = {0x1f, 0, 0, 1};

/* Float accumulator: arg0 = source (6-bit scalar register), arg1 left at 0. */
static void scalar_op(Ins *in, unsigned source, unsigned absolute, unsigned negate, unsigned dest, ScalarFlags f)
{
    unsigned at = field(in, FLOAT_ACC);
    set_bits(in->w, at, 6, source);
    set_bits(in->w, at + 6, 1, absolute);
    set_bits(in->w, at + 7, 1, negate);
    set_bits(in->w, at + 16, 6, dest);
    set_bits(in->w, at + 22, 1, f.output);
    set_bits(in->w, at + 23, 2, f.modifier);
    set_bits(in->w, at + 25, 5, f.op);
    set_bits(in->w, at + 30, 1, f.mul_in);
}

static uint16_t half(float f);

static void constant0(Ins *in, float x, float y, float z, float w)
{
    unsigned at = field(in, CONST0);
    const float v[4] = {x, y, z, w};
    for (unsigned i = 0; i < 4; i++) {
        set_bits(in->w, at + 16 * i, 16, half(v[i]));
    }
}

static unsigned words(const Ins *in)
{
    return (in->next + 31) / 32;
}

/* Writes the instructions one after the other from SHADER_VA; returns render state word 9. */
static uint32_t program(Ins *code, unsigned count)
{
    uint32_t va = SHADER_VA;
    for (unsigned i = 0; i < count; i++) {
        unsigned n = words(&code[i]);
        code[i].w[0] = n | (i == count - 1 ? 0x20u : 0) | code[i].fields << 7;
        for (unsigned j = 0; j < n; j++) {
            put32(va + 4 * j, code[i].w[j]);
        }
        va += 4 * n;
    }
    return SHADER_VA | words(&code[0]);
}

static uint16_t half(float f)
{
    /* Exact for the values used here: normal halves with at most 10 mantissa bits. */
    if (f == 0.0f) {
        return 0;
    }
    int e;
    float m = frexpf(fabsf(f), &e);
    unsigned mantissa = (unsigned)lrintf((m * 2.0f - 1.0f) * 1024.0f);
    return (uint16_t)((f < 0 ? 0x8000 : 0) | (unsigned)(e - 1 + 15) << 10 | mantissa);
}

/* count vec4 uniforms, uniform i = (i + 0.5, -(i + 0.25), 2^i, 0.125). */
static uint32_t uniforms(unsigned count, unsigned code)
{
    put32(UTABLE_VA, UDATA_VA);
    for (unsigned i = 0; i < count; i++) {
        float v[4] = {(float)i + 0.5f, -((float)i + 0.25f), ldexpf(1.0f, (int)i), 0.125f};
        for (unsigned c = 0; c < 4; c++) {
            uint16_t h = half(v[c]);
            memory_bytes[UDATA_VA - BASE_VA + 8 * i + 2 * c] = h & 0xff;
            memory_bytes[UDATA_VA - BASE_VA + 8 * i + 2 * c + 1] = h >> 8;
        }
    }
    return UTABLE_VA | code;
}

typedef struct {
    unsigned format, swap, width, height, layout, wrap;
    uint32_t texels;
} TexDesc;

static void texture(unsigned n, TexDesc t)
{
    uint32_t d[16] = {0};
    set_bits(d, 0, 6, t.format);
    set_bits(d, 7, 1, t.swap);
    set_bits(d, 42, 2, 1);
    set_bits(d, 75, 2, 3);
    set_bits(d, 77, 3, t.wrap);
    set_bits(d, 80, 3, t.wrap);
    set_bits(d, 86, 13, t.width);
    set_bits(d, 99, 13, t.height);
    set_bits(d, 192 + 13, 2, t.layout);
    set_bits(d, 192 + 30, 26, t.texels >> 6);
    put32(TTABLE_VA + 4 * n, DESC_VA + 0x40 * n);
    for (unsigned i = 0; i < 16; i++) {
        put32(DESC_VA + 0x40 * n + 4 * i, d[i]);
    }
}

static const TexDesc rgba32 = {0x16, 1, 32, 32, 3, 1, TEXELS_VA};

/* Texels of a 32 x 32 RGBA texture: texel number i in memory holds bytes (i & 0xff, i >> 8, 0x40, 0xff). */
static void numbered_texels(void)
{
    for (unsigned i = 0; i < 32 * 32; i++) {
        uint8_t *p = memory_bytes + (TEXELS_VA - BASE_VA) + 4 * i;
        p[0] = i & 0xff;
        p[1] = (uint8_t)(i >> 8);
        p[2] = 0x40;
        p[3] = 0xff;
    }
}

static void clear(void)
{
    memset(memory_bytes, 0, sizeof(memory_bytes));
    region_size = REGION_SIZE;
}

static void print_vec(const char *name, const float *v)
{
    printf("  %s %g %g %g %g\n", name, v[0], v[1], v[2], v[3]);
}

static MaliFsDraw draw;

static void load(const char *name, const uint32_t *rsw, unsigned varyings)
{
    char why[128] = "";
    bool ok = mali_fs_load(&draw, rsw, varyings, &memory, why, sizeof(why));
    printf("%s: %s\n", name, ok ? "loaded" : why);
}

static void run(const float (*varyings)[4], unsigned colour)
{
    char why[128] = "";
    float out[4] = {0};
    if (mali_fs_run(&draw, varyings, colour, &memory, out, why, sizeof(why))) {
        print_vec("out", out);
    } else {
        printf("  failed: %s\n", why);
    }
}

static void halves(void)
{
    const uint16_t h[] = {0x3c00, 0xc000, 0x3266, 0x0001, 0x7c00, 0xfc00};
    printf("halves");
    for (unsigned i = 0; i < sizeof(h) / sizeof(h[0]); i++) {
        printf(" %g", mali_half_to_float(h[i]));
    }
    printf(" nan %d\n", isnan(mali_half_to_float(0x7e00)));
}

static void fetches(void)
{
    clear();
    numbered_texels();
    MaliTexture t = {TEXELS_VA, 0x16, 32, 32, false};
    /* Texel (x, y) at the centre of its square. */
    const unsigned at[][2] = {{0, 0}, {1, 0}, {0, 1}, {1, 1}, {2, 0}, {0, 2}, {5, 9}, {15, 15}, {16, 0}, {0, 16},
                              {17, 18}};
    printf("texel numbers");
    for (unsigned i = 0; i < sizeof(at) / sizeof(at[0]); i++) {
        float out[4];
        mali_texture_fetch(&t, (at[i][0] + 0.5f) / 32, (at[i][1] + 0.5f) / 32, &memory, out);
        printf(" %u", (unsigned)lrintf(out[0] * 255) | (unsigned)lrintf(out[1] * 255) << 8);
    }
    printf("\n");
    printf("clamped");
    const float uv[][2] = {{-1.0f, 0.0f}, {2.0f, 0.0f}, {NAN, 1.0f}, {0.999f, 0.999f}};
    for (unsigned i = 0; i < 4; i++) {
        float out[4];
        mali_texture_fetch(&t, uv[i][0], uv[i][1], &memory, out);
        printf(" %u", (unsigned)lrintf(out[0] * 255) | (unsigned)lrintf(out[1] * 255) << 8);
    }
    printf("\n");
    /* 5-6-5, width 4 (one partial block): texels (0, 0) to (3, 0) are numbers 0, 1, 4 and 5 in the block. */
    MaliTexture c = {TEXELS_VA, 0x0e, 4, 1, false};
    const uint16_t texels[] = {0xf800, 0x07e0, 0x001f, 0x8410};
    const unsigned number[] = {0, 1, 4, 5};
    for (unsigned i = 0; i < 4; i++) {
        memory_bytes[TEXELS_VA - BASE_VA + 2 * number[i]] = texels[i] & 0xff;
        memory_bytes[TEXELS_VA - BASE_VA + 2 * number[i] + 1] = texels[i] >> 8;
    }
    printf("rgb565");
    for (unsigned x = 0; x < 4; x++) {
        float out[4];
        mali_texture_fetch(&c, (x + 0.5f) / 4, 0.5f, &memory, out);
        printf(" (%g %g %g %g)", out[0], out[1], out[2], out[3]);
    }
    printf("\n");
    /* Linear, 5-6-5: halfway between the red and green texel centres. */
    c.linear = true;
    float half_way[4];
    mali_texture_fetch(&c, 0.25f, 0.5f, &memory, half_way);
    printf("linear rgb565 (%g %g %g %g)\n", half_way[0], half_way[1], half_way[2], half_way[3]);
    MaliTexture far = {UNMAPPED_VA, 0x0e, 3, 1, false}, far_rgba = {UNMAPPED_VA, 0x16, 3, 1, false};
    float out[4];
    printf("unmapped texels %d %d\n", mali_texture_fetch(&far, 0, 0, &memory, out),
           mali_texture_fetch(&far_rgba, 0, 0, &memory, out));
    far.linear = far_rgba.linear = true;
    printf("unmapped linear texels %d %d\n", mali_texture_fetch(&far, 0.5f, 0, &memory, out),
           mali_texture_fetch(&far_rgba, 0.5f, 0, &memory, out));
}

/* Linear filtering of a 2 x 2 RGBA texture: red (0, 0), green (1, 0), blue (0, 1), white (1, 1), texel numbers 0,
 * 1, 3 and 2 in the block. Texel centres, points between them, the edges and NaN. */
static void linear_fetches(void)
{
    clear();
    const uint32_t texel[4] = {0xff0000ffu, 0xff00ff00u, 0xffffffffu, 0xffff0000u};
    for (unsigned i = 0; i < 4; i++) {
        put32(TEXELS_VA + 4 * i, texel[i]);
    }
    MaliTexture t = {TEXELS_VA, 0x16, 2, 2, true};
    const float uv[][2] = {{0.25f, 0.25f}, {0.5f, 0.25f}, {0.375f, 0.25f}, {0.5f, 0.5f},
                           {0.75f, 0.625f}, {0.0f, 0.0f}, {1.0f, 1.0f}, {NAN, 0.75f}};
    printf("linear");
    for (unsigned i = 0; i < sizeof(uv) / sizeof(uv[0]); i++) {
        float out[4];
        mali_texture_fetch(&t, uv[i][0], uv[i][1], &memory, out);
        printf(" (%g %g %g %g)", out[0], out[1], out[2], out[3]);
    }
    printf("\n");
}

/* nngnavi's shape: varying 0.xy straight to the sampler, texture 0, uniform 1, $0 = texture * uniform. */
static void textured_tint(void)
{
    clear();
    numbered_texels();
    texture(0, rgba32);
    Ins code[1];
    Ins *in = begin(&code[0]);
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 0);
    uniform(in, 0, 2, 0, 1);
    mul(in, (Src){R_TEXTURE, XYZW, 0, 0}, (Src){R_UNIFORM, XYZW, 0, 0}, 0, 0xf);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 1);
    rsw[11] = uniforms(2, 1); /* 16 bytes: two vec4 */
    rsw[12] = TTABLE_VA;
    rsw[13] = 1u << 14 | 0x20;
    load("textured tint", rsw, 1);
    printf("  instructions %u uniforms %u textures %u\n", draw.count, draw.uniform_count, draw.texture_count);
    /* Texel (3, 1) is number 0b0110 (x0^y0 = 0, y0 = 1, x1^y1 = 1, y1 = 0): bytes (6, 0, 0x40, 0xff), times
     * uniform 1 = (1.5, -1.25, 2, 0.125). */
    const float v[1][4] = {{3.5f / 32, 1.5f / 32, 0, 1}};
    run(v, 0);
}

/* nngnavi's map background (and gltest's scene 7): $0.xyz = texture, $0.w = const0.y. */
static void opaque_texture(void)
{
    clear();
    numbered_texels();
    texture(0, rgba32);
    Ins code[1];
    Ins *in = begin(&code[0]);
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 0);
    mov(in, (Src){R_TEXTURE, 0xa4, 0, 0}, 0, 0x7); /* .xyzz */
    scalar_op(in, SCALAR(R_CONST0, 1), 0, 0, SCALAR(0, 3), SCALAR_MOV);
    constant0(in, 0, 0.75f, 0, 0);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 1);
    rsw[12] = TTABLE_VA;
    rsw[13] = 1u << 14 | 0x20;
    load("opaque texture", rsw, 1);
    /* Texel (3, 1) is number 6: bytes (6, 0, 0x40, 0xff); alpha from the constant. */
    const float v[1][4] = {{3.5f / 32, 1.5f / 32, 0, 1}};
    run(v, 0);
}

/* Scalar moves: sources from const0 and registers, abs and negate, reads before writes, the scalar write after the
 * vec4 one in the same register, const0 as a vec4 source. */
static void scalar_moves(void)
{
    clear();
    Ins code[2];
    Ins *in = begin(&code[0]);
    uniform(in, 0, 2, 0, 0);                                       /* ^uniform = (0.5, -0.25, 1, 0.125) */
    mov(in, (Src){R_UNIFORM, XYZW, 0, 0}, 1, 0xf);                 /* $1 = ^uniform */
    scalar_op(in, SCALAR(R_CONST0, 1), 1, 0, SCALAR(1, 1), SCALAR_MOV); /* then $1.y = abs(-3) */
    constant0(in, 2, -3, 4, 0.5f);
    in = begin(&code[1]);
    mov(in, (Src){R_CONST0, WZYX, 0, 0}, 1, 0xf);                   /* $1 = (11, 10, 9, 8) */
    scalar_op(in, SCALAR(1, 1), 0, 1, SCALAR(2, 2), SCALAR_MOV);    /* $2.z = -$1.y as it was (3) */
    constant0(in, 8, 9, 10, 11);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 2);
    rsw[11] = uniforms(1, 0);
    load("scalar moves", rsw, 0);
    printf("  colour $1\n");
    run(NULL, 1);
    printf("  colour $2\n");
    run(NULL, 2);
    /* The first instruction alone: $1 = (0.5, 3, 1, 0.125). */
    code[0].w[0] |= 0x20;
    put32(SHADER_VA, code[0].w[0]);
    load("scalar move after the vec4 one", rsw, 0);
    run(NULL, 1);
}

/* gltest's shape: $0 = uniform 0 through the accumulator. */
static void flat_colour(void)
{
    clear();
    Ins code[1];
    Ins *in = begin(&code[0]);
    uniform(in, 0, 2, 0, 0);
    mov(in, (Src){R_UNIFORM, XYZW, 0, 0}, 0, 0xf);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 1);
    rsw[11] = uniforms(1, 0);
    load("flat colour", rsw, 0);
    run(NULL, 0);
}

/* Two instructions: registers, swizzles, abs and negate, masks, reads before writes, a unit with an empty mask. */
static void registers(const char *name, unsigned vec4)
{
    clear();
    Ins code[3];
    Ins *in = begin(&code[0]);
    varying(in, 0, 0, vec4, 15, 0, 1, 0xf);   /* $1 = varying 0 (vec4) */
    uniform(in, 0, 2, 0, 0);                  /* ^uniform = (0.5, -0.25, 1, 0.125) */
    mov(in, (Src){R_UNIFORM, XYZW, 0, 0}, 2, 0xf); /* $2 = ^uniform */
    in = begin(&code[1]);
    /* $3 = -$1.wzyx * abs($2); $1.xy = $3 as it was (0) */
    mul(in, (Src){1, WZYX, 0, 1}, (Src){2, XYZW, 1, 0}, 3, 0xf);
    mov(in, (Src){3, XYZW, 0, 0}, 1, 0x3);
    in = begin(&code[2]);
    varying(in, 0, 0, 1, 15, 0, 4, 0x5);      /* $4.xz = varying 0.xy, as x and z of (x, y, 0, 0) */
    mul(in, (Src){3, XYZW, 0, 0}, (Src){3, XYZW, 0, 0}, 9, 0); /* empty masks: nothing written */
    mov(in, (Src){3, XYZW, 0, 0}, 13, 0);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 3);
    rsw[11] = uniforms(1, 0);
    load(name, rsw, 1);
    const float v[1][4] = {{1.0f, 2.0f, 3.0f, 4.0f}};
    for (unsigned colour = 1; colour <= 4; colour++) {
        printf("  colour $%u\n", colour);
        run(v, colour);
    }
}

static void unmapped_texels(void)
{
    clear();
    TexDesc t = rgba32;
    t.texels = UNMAPPED_VA;
    texture(0, t);
    Ins code[1];
    Ins *in = begin(&code[0]);
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 0);
    mov(in, (Src){R_TEXTURE, XYZW, 0, 0}, 0, 0xf);
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 1);
    rsw[12] = TTABLE_VA;
    rsw[13] = 1u << 14;
    load("unmapped texels", rsw, 1);
    const float v[1][4] = {{0.5f, 0.5f, 0, 1}};
    run(v, 0);
}

/* One instruction made by build, loaded with one varying, one vec4 uniform and one texture. */
static void refuse(const char *name, void (*build)(Ins *))
{
    clear();
    numbered_texels();
    texture(0, rgba32);
    Ins code[1];
    build(begin(&code[0]));
    uint32_t rsw[16] = {0};
    rsw[9] = program(code, 1);
    rsw[11] = uniforms(1, 0);
    rsw[12] = TTABLE_VA;
    rsw[13] = 1u << 14;
    load(name, rsw, 1);
}

static void b_float_mul(Ins *in)
{
    field(in, FLOAT_MUL);
}
static void b_perspective(Ins *in)
{
    varying(in, 3, 0, 2, 15, 0, 1, 0xf);
}
static void b_register_source(Ins *in)
{
    varying(in, 0, 1, 2, 15, 0, 1, 0xf);
}
static void b_offset(Ins *in)
{
    varying(in, 0, 0, 2, 2, 0, 1, 0xf);
}
static void b_scalar(Ins *in)
{
    varying(in, 0, 0, 0, 15, 1, 1, 0xf);
}
static void b_zw(Ins *in)
{
    varying(in, 0, 0, 1, 15, 1, 1, 0xf);
}
static void b_varying_index(Ins *in)
{
    varying(in, 0, 0, 2, 15, 1, 1, 0xf);
}
static void b_varying_dest(Ins *in)
{
    varying(in, 0, 0, 2, 15, 0, 12, 0xf);
}
static void b_cube(Ins *in)
{
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0x1f, 0, 0);
}
static void b_lod(Ins *in)
{
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 1);
}
static void b_bias(Ins *in)
{
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 2);
}
static void b_sampler_offset(Ins *in)
{
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 0, 4);
}
static void b_no_coordinates(Ins *in)
{
    sampler(in, 0, 0, 0);
}
static void b_texture_index(Ins *in)
{
    varying(in, 0, 0, 1, 15, 0, 15, 3);
    sampler(in, 0, 1, 0);
}
static void b_temporary(Ins *in)
{
    uniform(in, 3, 2, 0, 0);
}
static void b_uniform_scalar(Ins *in)
{
    uniform(in, 0, 0, 0, 0);
}
static void b_uniform_offset(Ins *in)
{
    uniform(in, 0, 2, 1, 0);
}
static void b_uniform_index(Ins *in)
{
    uniform(in, 0, 2, 0, 1);
}
static void b_mul_op(Ins *in)
{
    vec_op(in, VEC4_MUL, 0x1f, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 0, 0xf, 0, 0);
}
static void b_shifted_mul(Ins *in)
{
    vec_op(in, VEC4_MUL, 1, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 0, 0xf, 0, 0);
}
static void b_modifier(Ins *in)
{
    vec_op(in, VEC4_MUL, 0, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 0, 0xf, 1, 0);
}
static void b_acc_add(Ins *in)
{
    vec_op(in, VEC4_ACC, 0, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 0, 0xf, 0, 0);
}
static void b_mul_in(Ins *in)
{
    vec_op(in, VEC4_ACC, 0x1f, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 0, 0xf, 0, 1);
}
static void b_dest(Ins *in)
{
    mul(in, (Src){0, XYZW, 0, 0}, (Src){0, XYZW, 0, 0}, 12, 0xf);
}
static void b_const(Ins *in)
{
    mul(in, (Src){0, XYZW, 0, 0}, (Src){12, XYZW, 0, 0}, 0, 0xf);
}
static void b_scalar_add(Ins *in)
{
    scalar_op(in, 0, 0, 0, 0, (ScalarFlags){0, 0, 0, 1});
}
static void b_scalar_modifier(Ins *in)
{
    scalar_op(in, 0, 0, 0, 0, (ScalarFlags){0x1f, 1, 0, 1});
}
static void b_scalar_mul_in(Ins *in)
{
    scalar_op(in, 0, 0, 0, 0, (ScalarFlags){0x1f, 0, 1, 1});
}
static void b_scalar_no_output(Ins *in)
{
    scalar_op(in, 0, 0, 0, 0, (ScalarFlags){0x1f, 0, 0, 0});
}
static void b_scalar_dest(Ins *in)
{
    scalar_op(in, 0, 0, 0, SCALAR(12, 3), SCALAR_MOV);
}
static void b_scalar_texture(Ins *in)
{
    scalar_op(in, SCALAR(R_TEXTURE, 0), 0, 0, 0, SCALAR_MOV);
}
static void b_scalar_const(Ins *in)
{
    scalar_op(in, SCALAR(R_CONST0, 0), 0, 0, 0, SCALAR_MOV);
}
static void b_texture_without_sampler(Ins *in)
{
    mov(in, (Src){R_TEXTURE, XYZW, 0, 0}, 0, 0xf);
}
static void b_uniform_without_load(Ins *in)
{
    mov(in, (Src){R_UNIFORM, XYZW, 0, 0}, 0, 0xf);
}

static void program_refusals(void)
{
    uint32_t rsw[16] = {0};
    Ins code[1];

    clear();
    rsw[9] = UNMAPPED_VA | 1;
    load("shader not mapped", rsw, 0);

    /* An instruction that says it is 8 words long in a region that ends after its first. */
    clear();
    begin(&code[0]);
    uniform(&code[0], 0, 2, 0, 0);
    rsw[9] = program(code, 1);
    put32(SHADER_VA, 8 | 0x20 | 1u << (7 + UNIFORM));
    region_size = 4;
    rsw[9] = SHADER_VA | 8;
    load("shader cut short", rsw, 0);

    clear();
    begin(&code[0]);
    uniform(&code[0], 0, 2, 0, 0);
    rsw[11] = uniforms(1, 0);
    rsw[9] = program(code, 1) + 1;
    load("first size", rsw, 0);
    put32(SHADER_VA, 0x20);
    rsw[9] = SHADER_VA;
    load("size 0", rsw, 0);

    /* A uniform field claimed in a 1-word instruction. */
    put32(SHADER_VA, 1 | 0x20 | 1u << (7 + UNIFORM));
    rsw[9] = SHADER_VA | 1;
    load("fields past the words", rsw, 0);

    /* 64 empty instructions without a stop. */
    clear();
    for (unsigned i = 0; i < MALI_FS_MAX_INSTRS; i++) {
        put32(SHADER_VA + 4 * i, 1);
    }
    rsw[9] = SHADER_VA | 1;
    rsw[11] = 0;
    load("no stop", rsw, 0);

    refuse("float mul", b_float_mul);
    refuse("perspective", b_perspective);
    refuse("register source", b_register_source);
    refuse("varying offset", b_offset);
    refuse("scalar varying", b_scalar);
    refuse("varying zw", b_zw);
    refuse("varying index", b_varying_index);
    refuse("varying dest", b_varying_dest);
    refuse("cube sampler", b_cube);
    refuse("explicit lod", b_lod);
    refuse("lod bias", b_bias);
    refuse("sampler offset", b_sampler_offset);
    refuse("sampler without coordinates", b_no_coordinates);
    refuse("texture index", b_texture_index);
    refuse("temporary load", b_temporary);
    refuse("scalar uniform", b_uniform_scalar);
    refuse("uniform offset", b_uniform_offset);
    refuse("uniform index", b_uniform_index);
    refuse("mul op mov", b_mul_op);
    refuse("shifted mul", b_shifted_mul);
    refuse("output modifier", b_modifier);
    refuse("acc add", b_acc_add);
    refuse("acc from mul", b_mul_in);
    refuse("dest register", b_dest);
    refuse("const source", b_const);
    refuse("scalar add", b_scalar_add);
    refuse("scalar modifier", b_scalar_modifier);
    refuse("scalar from mul", b_scalar_mul_in);
    refuse("scalar without output", b_scalar_no_output);
    refuse("scalar dest register", b_scalar_dest);
    refuse("scalar texture without sampler", b_scalar_texture);
    refuse("scalar const without constants", b_scalar_const);
    refuse("texture without sampler", b_texture_without_sampler);
    refuse("uniform without load", b_uniform_without_load);
}

static void data_refusals(void)
{
    uint32_t rsw[16] = {0};
    Ins code[1];
    clear();
    begin(&code[0]);
    mov(&code[0], (Src){0, XYZW, 0, 0}, 0, 0xf);
    rsw[9] = program(code, 1);

    rsw[11] = uniforms(1, 7); /* 1024 bytes */
    load("uniforms too large", rsw, 0);
    rsw[11] = UNMAPPED_VA;
    load("uniform table not mapped", rsw, 0);
    put32(UTABLE_VA, UNMAPPED_VA);
    rsw[11] = UTABLE_VA;
    load("uniform data not mapped", rsw, 0);
    rsw[11] = 0;

    rsw[13] = 5u << 14;
    load("five textures", rsw, 0);
    rsw[13] = 1u << 14;
    rsw[12] = UNMAPPED_VA;
    load("texture table not mapped", rsw, 0);
    rsw[12] = TTABLE_VA;
    put32(TTABLE_VA, UNMAPPED_VA);
    load("descriptor not mapped", rsw, 0);

    const struct {
        const char *name;
        TexDesc t;
    } bad[] = {
        {"rgba without swap", {0x16, 0, 4, 4, 3, 1, TEXELS_VA}},
        {"565 with swap", {0x0e, 1, 4, 4, 3, 1, TEXELS_VA}},
        {"format L8", {0x09, 0, 4, 4, 3, 1, TEXELS_VA}},
        {"linear layout", {0x16, 1, 4, 4, 0, 1, TEXELS_VA}},
        {"wrap repeat", {0x16, 1, 4, 4, 3, 0, TEXELS_VA}},
        {"width 0", {0x16, 1, 0, 4, 3, 1, TEXELS_VA}},
        {"height 0", {0x0e, 0, 4, 0, 3, 1, TEXELS_VA}},
    };
    for (unsigned i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        texture(0, bad[i].t);
        load(bad[i].name, rsw, 0);
    }

    /* A valid descriptor with one sampling field changed. */
    const struct {
        const char *name;
        unsigned offset, n, value;
    } sampling[] = {
        {"unnormalised", 39, 1, 1}, {"cube", 41, 1, 1},     {"3D", 42, 2, 2},          {"min lod", 44, 8, 1},
        {"stride", 72, 1, 1},       {"mipmaps", 73, 2, 1}, {"linear min", 75, 1, 0}, {"linear mag", 76, 1, 0},
        {"linear", 75, 2, 0},
    };
    for (unsigned i = 0; i < sizeof(sampling) / sizeof(sampling[0]); i++) {
        texture(0, rgba32);
        uint32_t d[16];
        for (unsigned w = 0; w < 16; w++) {
            read_va(NULL, DESC_VA + 4 * w, &d[w], 4);
        }
        set_bits(d, sampling[i].offset, sampling[i].n, sampling[i].value);
        for (unsigned w = 0; w < 16; w++) {
            put32(DESC_VA + 4 * w, d[w]);
        }
        load(sampling[i].name, rsw, 0);
    }
}

int main(void)
{
    halves();
    fetches();
    linear_fetches();
    textured_tint();
    opaque_texture();
    scalar_moves();
    flat_colour();
    registers("registers", 2);
    registers("registers, the other vec4 alignment", 3);
    unmapped_texels();
    program_refusals();
    data_refusals();
    return 0;
}
