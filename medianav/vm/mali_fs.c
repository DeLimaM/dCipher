/*
 * Mali-200 PP fragment shader: see mali_fs.h.
 *
 * Inside an instruction the units run in their pipeline order (varying, sampler, uniform, vec4 multiply, vec4
 * accumulator, float accumulator): the sampler takes the coordinates that the varying unit has just loaded, the
 * arithmetic units read the texture, uniform and constant pipeline registers of the same instruction, and read
 * registers as they were before it; register writes land at the end of the instruction, in unit order. The float
 * accumulator's move takes its first source, as Lima's codegen.c writes it and its disasm.c prints it. Arithmetic is
 * done in single precision, where the hardware works in half precision: a choice, the model does not round to 16 bits.
 */
#include "mali_fs.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

/* Fields of an instruction, in the order and with the sizes in bits that Lima's codegen.h gives. */
enum {
    FIELD_VARYING,
    FIELD_SAMPLER,
    FIELD_UNIFORM,
    FIELD_VEC4_MUL,
    FIELD_FLOAT_MUL,
    FIELD_VEC4_ACC,
    FIELD_FLOAT_ACC,
    FIELD_COMBINE,
    FIELD_TEMP_WRITE,
    FIELD_BRANCH,
    FIELD_CONST0,
    FIELD_CONST1,
    FIELD_COUNT,
};

static const unsigned field_bits[FIELD_COUNT] = {34, 62, 41, 43, 30, 44, 31, 30, 41, 73, 64, 64};
static const char *const field_names[FIELD_COUNT] = {
    "varying", "sampler",  "uniform",   "vec4 mul", "float mul", "vec4 acc",
    "float acc", "combine", "temp write", "branch", "const0",    "const1",
};

#define INSTR_MAX_WORDS 31 /* size field of the control word: 5 bits */
#define CTRL_COUNT(c) ((c) & 0x1f)
#define CTRL_STOP 0x20u
#define CTRL_FIELDS(c) (((c) >> 7) & 0xfff)

#define REG_CONST0 12
#define REG_TEXTURE 14
#define REG_UNIFORM 15
#define VARYING_NO_REG 15
#define VEC4_MUL_OP_MUL 0
#define VEC4_ACC_OP_MOV 0x1f
#define FLOAT_ACC_OP_MOV 0x1f
#define SAMPLER_TYPE_GENERIC 0

#define TEX_DESC_WORDS 8
#define TEX_BLOCK 16

static bool __attribute__((format(printf, 3, 4))) fail(char *why, size_t len, const char *format, ...)
{
    va_list args;
    va_start(args, format);
    vsnprintf(why, len, format, args);
    va_end(args);
    return false;
}

/* n bits (at most 32) from bit offset of a little-endian word array. */
static uint32_t bits(const uint32_t *w, unsigned offset, unsigned n)
{
    uint64_t v = 0;
    for (unsigned i = 0; i < n; i++) {
        unsigned b = offset + i;
        v |= (uint64_t)((w[b / 32] >> (b % 32)) & 1) << i;
    }
    return (uint32_t)v;
}

float mali_half_to_float(uint16_t half)
{
    unsigned exponent = (half >> 10) & 0x1f, mantissa = half & 0x3ff;
    float v;
    if (exponent == 0) {
        v = ldexpf((float)mantissa, -24);
    } else if (exponent == 31) {
        v = mantissa ? NAN : INFINITY;
    } else {
        v = ldexpf((float)(mantissa | 0x400), (int)exponent - 25);
    }
    return (half & 0x8000) ? -v : v;
}

typedef struct {
    unsigned at; /* instruction number, for the reasons */
    unsigned varyings, uniforms, textures;
    char *why;
    size_t len;
} Context;

/* A register or a pipeline register that the instruction loads. */
static bool readable(const MaliFsInstr *in, unsigned reg)
{
    return reg < MALI_FS_REGS || (reg == REG_CONST0 && in->constant) || (reg == REG_TEXTURE && in->sampler) ||
           (reg == REG_UNIFORM && in->uniform);
}

static bool decode_source(const Context *c, const MaliFsInstr *in, const char *unit, unsigned arg, const uint32_t *w,
                          unsigned offset, MaliFsSource *s)
{
    s->reg = bits(w, offset, 4);
    s->swizzle = (uint8_t)bits(w, offset + 4, 8);
    s->absolute = bits(w, offset + 12, 1);
    s->negate = bits(w, offset + 13, 1);
    if (readable(in, s->reg)) {
        return true;
    }
    return fail(c->why, c->len, "instruction %u: %s source %u reads register %u, not modelled here", c->at, unit,
                arg, s->reg);
}

/* vec4 multiply and accumulator fields share their first 43 bits: two sources, dest, mask, modifier, op. */
static bool decode_vec_op(const Context *c, const MaliFsInstr *in, bool acc, const uint32_t *w, unsigned offset,
                          MaliFsVecOp *op)
{
    const char *unit = acc ? "vec4 acc" : "vec4 mul";
    unsigned code = bits(w, offset + 38, 5), modifier = bits(w, offset + 36, 2);
    unsigned want = acc ? VEC4_ACC_OP_MOV : VEC4_MUL_OP_MUL;
    if (code != want) {
        return fail(c->why, c->len, "instruction %u: %s op 0x%02x not modelled", c->at, unit, code);
    }
    if (modifier) {
        return fail(c->why, c->len, "instruction %u: %s output modifier %u not modelled", c->at, unit, modifier);
    }
    if (acc && bits(w, offset + 43, 1)) {
        return fail(c->why, c->len, "instruction %u: vec4 acc input from the multiplier not modelled", c->at);
    }
    op->present = true;
    op->dest = bits(w, offset + 28, 4);
    op->mask = bits(w, offset + 32, 4);
    if (op->mask && op->dest >= MALI_FS_REGS) {
        return fail(c->why, c->len, "instruction %u: %s writes register %u", c->at, unit, op->dest);
    }
    for (unsigned arg = 0; arg < (acc ? 1u : 2u); arg++) {
        if (!decode_source(c, in, unit, arg, w, offset + 14 * arg, &op->arg[arg])) {
            return false;
        }
    }
    return true;
}

/* Float accumulator, Lima's ppir_codegen_field_float_acc: two 8-bit sources (6-bit register and component, absolute,
 * negate), 6-bit dest, output enable, modifier, op, input from the scalar multiplier. */
static bool decode_float_acc(const Context *c, MaliFsInstr *in, const uint32_t *w, unsigned offset)
{
    MaliFsScalarOp *op = &in->scalar;
    unsigned output = bits(w, offset + 22, 1), modifier = bits(w, offset + 23, 2);
    unsigned code = bits(w, offset + 25, 5), mul_in = bits(w, offset + 30, 1);
    if (code != FLOAT_ACC_OP_MOV) {
        return fail(c->why, c->len, "instruction %u: float acc op 0x%02x not modelled", c->at, code);
    }
    if (modifier || mul_in || !output) {
        return fail(c->why, c->len,
                    "instruction %u: float acc modifier %u, multiplier input %u, output %u not modelled", c->at,
                    modifier, mul_in, output);
    }
    op->source = bits(w, offset, 6);
    op->absolute = bits(w, offset + 6, 1);
    op->negate = bits(w, offset + 7, 1);
    op->dest = bits(w, offset + 16, 6);
    if (op->dest >> 2 >= MALI_FS_REGS) {
        return fail(c->why, c->len, "instruction %u: float acc writes register %u", c->at, op->dest >> 2);
    }
    if (!readable(in, op->source >> 2)) {
        return fail(c->why, c->len, "instruction %u: float acc source reads register %u, not modelled here", c->at,
                    op->source >> 2);
    }
    op->present = true;
    return true;
}

static void decode_constant(MaliFsInstr *in, const uint32_t *w, unsigned offset)
{
    for (unsigned i = 0; i < 4; i++) {
        in->constant0[i] = mali_half_to_float((uint16_t)bits(w, offset + 16 * i, 16));
    }
}

static bool decode_varying(const Context *c, MaliFsInstr *in, const uint32_t *w, unsigned offset)
{
    unsigned perspective = bits(w, offset, 2), source_type = bits(w, offset + 2, 2);
    unsigned alignment = bits(w, offset + 5, 2), offset_vector = bits(w, offset + 10, 4);
    unsigned index = bits(w, offset + 18, 6);
    if (source_type || perspective || offset_vector != 15) {
        return fail(c->why, c->len, "instruction %u: varying source type %u perspective %u offset %u not modelled",
                    c->at, source_type, perspective, offset_vector);
    }
    if (alignment >= 2) { /* the index counts vec4 with both (codegen.c of Mesa's lima) */
        in->varying_index = index;
        in->varying_components = 4;
    } else if (alignment == 1 && !(index & 1)) {
        in->varying_index = index >> 1;
        in->varying_components = 2;
    } else {
        return fail(c->why, c->len, "instruction %u: varying alignment %u index %u not modelled", c->at, alignment,
                    index);
    }
    if (in->varying_index >= c->varyings) {
        return fail(c->why, c->len, "instruction %u: varying %u, the draw has %u", c->at, in->varying_index,
                    c->varyings);
    }
    in->varying_dest = bits(w, offset + 24, 4);
    in->varying_mask = bits(w, offset + 28, 4);
    if (in->varying_dest != VARYING_NO_REG && in->varying_dest >= MALI_FS_REGS) {
        return fail(c->why, c->len, "instruction %u: varying writes register %u", c->at, in->varying_dest);
    }
    in->varying = true;
    return true;
}

static bool decode_sampler(const Context *c, MaliFsInstr *in, const uint32_t *w, unsigned offset)
{
    unsigned explicit_lod = bits(w, offset + 17, 1), lod_bias = bits(w, offset + 18, 1);
    unsigned type = bits(w, offset + 24, 5), offset_en = bits(w, offset + 29, 1), index = bits(w, offset + 30, 12);
    if (explicit_lod || lod_bias || type != SAMPLER_TYPE_GENERIC || offset_en) {
        return fail(c->why, c->len, "instruction %u: sampler type %u lod %u bias %u offset %u not modelled", c->at,
                    type, explicit_lod, lod_bias, offset_en);
    }
    if (!in->varying) {
        return fail(c->why, c->len, "instruction %u: sampler without a varying load for its coordinates", c->at);
    }
    if (index >= c->textures) {
        return fail(c->why, c->len, "instruction %u: texture %u, the render state has %u", c->at, index, c->textures);
    }
    in->sampler = true;
    in->sampler_index = index;
    return true;
}

static bool decode_uniform(const Context *c, MaliFsInstr *in, const uint32_t *w, unsigned offset)
{
    unsigned source = bits(w, offset, 2), alignment = bits(w, offset + 10, 2), offset_en = bits(w, offset + 24, 1);
    unsigned index = bits(w, offset + 25, 16);
    if (source || alignment != 2 || offset_en) {
        return fail(c->why, c->len, "instruction %u: uniform source %u alignment %u offset %u not modelled", c->at,
                    source, alignment, offset_en);
    }
    if (index >= c->uniforms) {
        return fail(c->why, c->len, "instruction %u: uniform %u, the render state has %u", c->at, index, c->uniforms);
    }
    in->uniform = true;
    in->uniform_index = index;
    return true;
}

/* Decodes the instruction in w (its control word first, words in all). */
static bool decode(const Context *c, const uint32_t *w, unsigned words, MaliFsInstr *in)
{
    memset(in, 0, sizeof(*in));
    unsigned fields = CTRL_FIELDS(w[0]), offset = 32;
    /* Sources are checked as they are decoded, before the constants that come last. */
    in->constant = fields >> FIELD_CONST0 & 1;
    for (unsigned field = 0; field < FIELD_COUNT; field++) {
        if (!(fields >> field & 1)) {
            continue;
        }
        if (offset + field_bits[field] > words * 32) {
            return fail(c->why, c->len, "instruction %u: fields past its %u words", c->at, words);
        }
        bool ok;
        switch (field) {
        case FIELD_VARYING:
            ok = decode_varying(c, in, w, offset);
            break;
        case FIELD_SAMPLER:
            ok = decode_sampler(c, in, w, offset);
            break;
        case FIELD_UNIFORM:
            ok = decode_uniform(c, in, w, offset);
            break;
        case FIELD_VEC4_MUL:
            ok = decode_vec_op(c, in, false, w, offset, &in->mul);
            break;
        case FIELD_VEC4_ACC:
            ok = decode_vec_op(c, in, true, w, offset, &in->acc);
            break;
        case FIELD_FLOAT_ACC:
            ok = decode_float_acc(c, in, w, offset);
            break;
        case FIELD_CONST0:
            decode_constant(in, w, offset);
            ok = true;
            break;
        default:
            return fail(c->why, c->len, "instruction %u: %s field not modelled", c->at, field_names[field]);
        }
        if (!ok) {
            return false;
        }
        offset += field_bits[field];
    }
    return true;
}

static bool load_program(MaliFsDraw *draw, Context *c, uint32_t word, const MaliMemory *mem)
{
    uint32_t va = word & ~0x1fu;
    unsigned size = word & 0x1f;
    for (draw->count = 0; draw->count < MALI_FS_MAX_INSTRS; draw->count++) {
        uint32_t w[INSTR_MAX_WORDS];
        c->at = draw->count;
        if (!mem->read(mem->opaque, va, w, 4)) {
            return fail(c->why, c->len, "shader 0x%08x not mapped", va);
        }
        unsigned words = CTRL_COUNT(w[0]);
        if (!words || (draw->count == 0 && words != size)) {
            return fail(c->why, c->len, "instruction %u: size %u, expected %u", c->at, words, size);
        }
        if (!mem->read(mem->opaque, va, w, words * 4)) {
            return fail(c->why, c->len, "shader 0x%08x not mapped", va);
        }
        if (!decode(c, w, words, &draw->code[draw->count])) {
            return false;
        }
        if (w[0] & CTRL_STOP) {
            draw->count++;
            return true;
        }
        va += words * 4;
    }
    return fail(c->why, c->len, "shader 0x%08x: no stop within %u instructions", word & ~0x1fu, MALI_FS_MAX_INSTRS);
}

static bool load_uniforms(MaliFsDraw *draw, const Context *c, uint32_t word, const MaliMemory *mem)
{
    draw->uniform_count = 0;
    if (!(word & ~0xfu)) {
        return true;
    }
    uint32_t table = word & ~0xfu, va;
    unsigned bytes = 8u << (word & 0xf);
    if (bytes > MALI_FS_MAX_UNIFORMS * 8) {
        return fail(c->why, c->len, "fragment uniforms: %u bytes, more than modelled", bytes);
    }
    uint8_t data[MALI_FS_MAX_UNIFORMS * 8];
    if (!mem->read(mem->opaque, table, &va, 4) || !mem->read(mem->opaque, va, data, bytes)) {
        return fail(c->why, c->len, "fragment uniforms at 0x%08x not mapped", table);
    }
    draw->uniform_count = bytes / 8;
    for (unsigned i = 0; i < bytes / 2; i++) {
        draw->uniforms[i / 4][i % 4] = mali_half_to_float((uint16_t)(data[2 * i] | data[2 * i + 1] << 8));
    }
    return true;
}

static bool load_texture(MaliTexture *t, const Context *c, unsigned n, uint32_t va, const MaliMemory *mem)
{
    uint32_t d[TEX_DESC_WORDS];
    if (!mem->read(mem->opaque, va, d, sizeof(d))) {
        return fail(c->why, c->len, "texture %u: descriptor 0x%08x not mapped", n, va);
    }
    unsigned format = bits(d, 0, 6), swap = bits(d, 7, 1), layout = bits(d, 192 + 13, 2);
    bool rgba = format == MALI_TEX_RGBA_8888 && swap, rgb565 = format == MALI_TEX_BGR_565 && !swap;
    if (!rgba && !rgb565) {
        return fail(c->why, c->len, "texture %u: format 0x%02x swap %u not modelled", n, format, swap);
    }
    if (layout != MALI_TEX_LAYOUT_BLOCKS) {
        return fail(c->why, c->len, "texture %u: layout %u not modelled", n, layout);
    }
    /* 2D, normalised coordinates, no stride, one level, the same filtering both ways (bits 75 and 76: nearest when
     * set, linear when clear; with one level, magnification and minification then need no level of detail), clamp
     * to edge on s and t. */
    unsigned filter = bits(d, 75, 2);
    if (bits(d, 39, 1) || bits(d, 41, 1) || bits(d, 42, 2) != 1 || bits(d, 44, 25) || bits(d, 72, 3) ||
        (filter != 0 && filter != 3) || bits(d, 77, 6) != 011) {
        return fail(c->why, c->len, "texture %u: sampling words %08x %08x %08x not modelled", n, d[1], d[2], d[3]);
    }
    t->format = format;
    t->linear = filter == 0;
    t->width = bits(d, 86, 13);
    t->height = bits(d, 99, 13);
    t->texels = bits(d, 192 + 30, 26) << 6;
    if (!t->width || !t->height) {
        return fail(c->why, c->len, "texture %u: size %u by %u", n, t->width, t->height);
    }
    return true;
}

static bool load_textures(MaliFsDraw *draw, const Context *c, const uint32_t *rsw, const MaliMemory *mem)
{
    draw->texture_count = (rsw[MALI_RSW_AUX0] >> 14) & 0x3f;
    if (!draw->texture_count) {
        return true;
    }
    if (draw->texture_count > MALI_FS_MAX_TEXTURES) {
        return fail(c->why, c->len, "%u textures, more than modelled", draw->texture_count);
    }
    uint32_t table[MALI_FS_MAX_TEXTURES];
    if (!mem->read(mem->opaque, rsw[MALI_RSW_TEXTURES], table, draw->texture_count * 4)) {
        return fail(c->why, c->len, "texture table 0x%08x not mapped", rsw[MALI_RSW_TEXTURES]);
    }
    for (unsigned n = 0; n < draw->texture_count; n++) {
        if (!load_texture(&draw->textures[n], c, n, table[n], mem)) {
            return false;
        }
    }
    return true;
}

bool mali_fs_load(MaliFsDraw *draw, const uint32_t *rsw, unsigned varying_count, const MaliMemory *mem, char *why,
                  size_t why_len)
{
    Context c = {0, varying_count, 0, 0, why, why_len};
    if (!load_uniforms(draw, &c, rsw[MALI_RSW_UNIFORMS], mem) || !load_textures(draw, &c, rsw, mem)) {
        return false;
    }
    c.uniforms = draw->uniform_count;
    c.textures = draw->texture_count;
    return load_program(draw, &c, rsw[MALI_RSW_SHADER], mem);
}

/* Texel number inside a 16 x 16 block. */
static unsigned interleave(unsigned x, unsigned y)
{
    unsigned n = 0;
    for (unsigned i = 0; i < 4; i++) {
        unsigned xi = (x >> i) & 1, yi = (y >> i) & 1;
        n |= (xi ^ yi) << (2 * i) | yi << (2 * i + 1);
    }
    return n;
}

/* Nearest texel along one axis, clamped to the edge (NaN goes to 0). */
static unsigned nearest(float coordinate, unsigned size)
{
    if (!(coordinate > 0.0f)) {
        return 0;
    }
    float scaled = coordinate * (float)size;
    return scaled >= (float)size ? size - 1 : (unsigned)scaled;
}

/* Texel at (x, y), converted to floats. */
static bool fetch_texel(const MaliTexture *texture, unsigned x, unsigned y, const MaliMemory *mem, float out[4])
{
    unsigned blocks_per_row = (texture->width + TEX_BLOCK - 1) / TEX_BLOCK;
    unsigned index = ((y / TEX_BLOCK) * blocks_per_row + x / TEX_BLOCK) * TEX_BLOCK * TEX_BLOCK +
                     interleave(x % TEX_BLOCK, y % TEX_BLOCK);
    uint8_t p[4];
    if (texture->format == MALI_TEX_BGR_565) {
        if (!mem->read(mem->opaque, texture->texels + index * 2, p, 2)) {
            return false;
        }
        unsigned texel = p[0] | p[1] << 8;
        out[0] = (float)(texel >> 11) / 31.0f;
        out[1] = (float)((texel >> 5) & 0x3f) / 63.0f;
        out[2] = (float)(texel & 0x1f) / 31.0f;
        out[3] = 1.0f;
        return true;
    }
    if (!mem->read(mem->opaque, texture->texels + index * 4, p, 4)) {
        return false;
    }
    for (unsigned i = 0; i < 4; i++) {
        out[i] = (float)p[i] / 255.0f;
    }
    return true;
}

/* Linear filtering along one axis: the texel left of the sample point (texel centres at n + 0.5), the one right of
 * it and the weight of the right one, both texels clamped to the edge (NaN goes to the first texel). */
static void linear(float coordinate, unsigned size, unsigned *first, unsigned *second, float *weight)
{
    float scaled = coordinate * (float)size - 0.5f;
    if (!(scaled > 0.0f)) {
        *first = *second = 0;
        *weight = 0.0f;
        return;
    }
    if (scaled >= (float)(size - 1)) {
        *first = *second = size - 1;
        *weight = 0.0f;
        return;
    }
    float base = floorf(scaled);
    *first = (unsigned)base;
    *second = *first + 1;
    *weight = scaled - base;
}

bool mali_texture_fetch(const MaliTexture *texture, float u, float v, const MaliMemory *mem, float out[4])
{
    if (!texture->linear) {
        return fetch_texel(texture, nearest(u, texture->width), nearest(v, texture->height), mem, out);
    }
    unsigned x[2], y[2];
    float wx, wy, texel[2][2][4];
    linear(u, texture->width, &x[0], &x[1], &wx);
    linear(v, texture->height, &y[0], &y[1], &wy);
    for (unsigned j = 0; j < 2; j++) {
        for (unsigned i = 0; i < 2; i++) {
            if (!fetch_texel(texture, x[i], y[j], mem, texel[j][i])) {
                return false;
            }
        }
    }
    for (unsigned c = 0; c < 4; c++) {
        float top = texel[0][0][c] + (texel[0][1][c] - texel[0][0][c]) * wx;
        float bottom = texel[1][0][c] + (texel[1][1][c] - texel[1][0][c]) * wx;
        out[c] = top + (bottom - top) * wy;
    }
    return true;
}

/* The pipeline registers of an instruction, beside the registers. */
typedef struct {
    const float (*regs)[4];
    const float *texture, *uniform, *constant;
} Sources;

static const float *source_vector(const Sources *in, unsigned reg)
{
    switch (reg) {
    case REG_CONST0:
        return in->constant;
    case REG_TEXTURE:
        return in->texture;
    case REG_UNIFORM:
        return in->uniform;
    default:
        return in->regs[reg];
    }
}

static void read_source(const MaliFsSource *s, const Sources *in, float out[4])
{
    const float *v = source_vector(in, s->reg);
    for (unsigned i = 0; i < 4; i++) {
        float x = v[(s->swizzle >> (2 * i)) & 3];
        x = s->absolute ? fabsf(x) : x;
        out[i] = s->negate ? -x : x;
    }
}

static void write_masked(float *dest, const float *value, unsigned mask)
{
    for (unsigned i = 0; i < 4; i++) {
        if (mask >> i & 1) {
            dest[i] = value[i];
        }
    }
}

bool mali_fs_run(const MaliFsDraw *draw, const float (*varyings)[4], unsigned colour_reg, const MaliMemory *mem,
                 float out[4], char *why, size_t why_len)
{
    float regs[MALI_FS_REGS][4] = {{0}};
    for (unsigned n = 0; n < draw->count; n++) {
        const MaliFsInstr *in = &draw->code[n];
        float varying[4] = {0}, texture[4] = {0}, uniform[4] = {0}, mul[4], acc[4], scalar = 0;
        const Sources sources = {(const float (*)[4])regs, texture, uniform, in->constant0};
        if (in->varying) {
            memcpy(varying, varyings[in->varying_index], in->varying_components * sizeof(float));
        }
        if (in->sampler) {
            const MaliTexture *t = &draw->textures[in->sampler_index];
            if (!mali_texture_fetch(t, varying[0], varying[1], mem, texture)) {
                return fail(why, why_len, "texture %u: texels at 0x%08x not mapped", in->sampler_index, t->texels);
            }
        }
        if (in->uniform) {
            memcpy(uniform, draw->uniforms[in->uniform_index], sizeof(uniform));
        }
        if (in->mul.present) {
            float a[4], b[4];
            read_source(&in->mul.arg[0], &sources, a);
            read_source(&in->mul.arg[1], &sources, b);
            for (unsigned i = 0; i < 4; i++) {
                mul[i] = a[i] * b[i];
            }
        }
        if (in->acc.present) {
            read_source(&in->acc.arg[0], &sources, acc);
        }
        if (in->scalar.present) {
            scalar = source_vector(&sources, in->scalar.source >> 2)[in->scalar.source & 3];
            scalar = in->scalar.absolute ? fabsf(scalar) : scalar;
            scalar = in->scalar.negate ? -scalar : scalar;
        }
        if (in->varying && in->varying_dest != VARYING_NO_REG) {
            write_masked(regs[in->varying_dest], varying, in->varying_mask);
        }
        /* A unit with an empty mask only feeds the next one; its dest field is then not a register. */
        if (in->mul.present && in->mul.mask) {
            write_masked(regs[in->mul.dest], mul, in->mul.mask);
        }
        if (in->acc.present && in->acc.mask) {
            write_masked(regs[in->acc.dest], acc, in->acc.mask);
        }
        if (in->scalar.present) {
            regs[in->scalar.dest >> 2][in->scalar.dest & 3] = scalar;
        }
    }
    memcpy(out, regs[colour_reg], 4 * sizeof(float));
    return true;
}
