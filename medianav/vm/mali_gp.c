/*
 * Mali-200 GP vertex shader: see mali_gp.h.
 *
 * The model runs only the operations seen in the shaders of nngnavi.exe and gltest.exe: acc add, mul, the complex1 and
 * complex2 steps around rcp, complex rcp and move, pass move and clamp; register and varying stores. Anything else
 * (other operations, temporaries, branches, address offsets) is refused with one logged line, and the draw is left
 * out. rcp is computed exactly and complex1 gives its first source (rcp's result), complex2 its product, which only
 * complex1 may read: Lima names these steps without saying what the hardware computes, so this is a choice.
 *
 * Each instruction reads its sources from: register 0 (an attribute or a register vector), register 1, a uniform
 * vector, the results of the units in the two previous instructions, or register 0 of the previous instruction.
 * Stores take place once all units have their result. The history starts at zero for every vertex.
 */
#include "mali_gp.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

enum { UNIT_ACC0, UNIT_ACC1, UNIT_MUL0, UNIT_MUL1, UNIT_PASS, UNIT_COMPLEX, UNITS };

/* Sources (codegen.h, gpir_codegen_src). */
enum {
    SRC_ATTRIB_X = 0,
    SRC_REGISTER_X = 4,
    SRC_UNKNOWN_0 = 8,
    SRC_LOAD_X = 12,
    SRC_P1_ACC0 = 16,
    SRC_P1_ACC1 = 17,
    SRC_P1_MUL0 = 18,
    SRC_P1_MUL1 = 19,
    SRC_P1_PASS = 20,
    SRC_UNUSED = 21,
    SRC_IDENT = 22, /* 0 as an acc's second source, 1 as a mul's second source, else the previous complex result */
    SRC_P2_PASS = 23,
    SRC_P2_ACC0 = 24,
    SRC_P2_ACC1 = 25,
    SRC_P2_MUL0 = 26,
    SRC_P2_MUL1 = 27,
    SRC_P1_ATTRIB_X = 28,
};

enum { LOAD_OFFSET_NONE = 7 };
enum { STORE_SRC_MUL0 = 2, STORE_SRC_UNKNOWN = 5, STORE_SRC_COMPLEX = 6, STORE_SRC_NONE = 7 };
enum { ACC_ADD = 0 };
enum { COMPLEX_NOP = 0, COMPLEX_RCP = 5, COMPLEX_PASS = 9 };
enum { MUL_MUL = 0, MUL_COMPLEX1 = 1, MUL_COMPLEX2 = 3 };
enum { PASS_PASS = 2, PASS_CLAMP = 6 };

/* Fields of an instruction: bit position and width in its 128 bits (codegen.h, gpir_codegen_instr, packed from bit
 * 0 of the first little-endian word). */
typedef struct {
    unsigned mul_src[2][2], mul_neg[2];
    unsigned acc_src[2][2], acc_neg[2][2];
    unsigned load_addr, load_offset, register0_addr, register0_attribute, register1_addr;
    unsigned store_temporary[2], branch;
    unsigned store_src[4]; /* x and y of store 0, z and w of store 1 */
    unsigned acc_op, complex_op, store_addr[2], store_varying[2], mul_op, pass_op, complex_src, pass_src, unknown_1;
} Instr;

static unsigned bits(const uint8_t *code, unsigned pos, unsigned width)
{
    unsigned value = 0;
    for (unsigned i = 0; i < width; i++) {
        value |= ((code[(pos + i) / 8] >> ((pos + i) % 8)) & 1u) << i;
    }
    return value;
}

static Instr decode(const uint8_t *code)
{
    Instr in;
    in.mul_src[0][0] = bits(code, 0, 5);
    in.mul_src[0][1] = bits(code, 5, 5);
    in.mul_src[1][0] = bits(code, 10, 5);
    in.mul_src[1][1] = bits(code, 15, 5);
    in.mul_neg[0] = bits(code, 20, 1);
    in.mul_neg[1] = bits(code, 21, 1);
    in.acc_src[0][0] = bits(code, 22, 5);
    in.acc_src[0][1] = bits(code, 27, 5);
    in.acc_src[1][0] = bits(code, 32, 5);
    in.acc_src[1][1] = bits(code, 37, 5);
    in.acc_neg[0][0] = bits(code, 42, 1);
    in.acc_neg[0][1] = bits(code, 43, 1);
    in.acc_neg[1][0] = bits(code, 44, 1);
    in.acc_neg[1][1] = bits(code, 45, 1);
    in.load_addr = bits(code, 46, 9);
    in.load_offset = bits(code, 55, 3);
    in.register0_addr = bits(code, 58, 4);
    in.register0_attribute = bits(code, 62, 1);
    in.register1_addr = bits(code, 63, 4);
    in.store_temporary[0] = bits(code, 67, 1);
    in.store_temporary[1] = bits(code, 68, 1);
    in.branch = bits(code, 69, 1);
    for (unsigned c = 0; c < 4; c++) {
        in.store_src[c] = bits(code, 71 + 3 * c, 3);
    }
    in.acc_op = bits(code, 83, 3);
    in.complex_op = bits(code, 86, 4);
    in.store_addr[0] = bits(code, 90, 4);
    in.store_varying[0] = bits(code, 94, 1);
    in.store_addr[1] = bits(code, 95, 4);
    in.store_varying[1] = bits(code, 99, 1);
    in.mul_op = bits(code, 100, 3);
    in.pass_op = bits(code, 103, 3);
    in.complex_src = bits(code, 106, 5);
    in.pass_src = bits(code, 111, 5);
    in.unknown_1 = bits(code, 116, 4);
    return in;
}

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

static bool acc_used(const Instr *in, unsigned i)
{
    return in->acc_src[i][0] != SRC_UNUSED;
}

static bool mul_used(const Instr *in, unsigned i)
{
    return in->mul_src[i][0] != SRC_UNUSED && in->mul_src[i][1] != SRC_UNUSED;
}

static bool complex_used(const Instr *in)
{
    return in->complex_src != SRC_UNUSED && in->complex_op != COMPLEX_NOP;
}

/* Sources an instruction reads, SRC_UNUSED where it reads none; complex1 reads its four. */
static unsigned sources(const Instr *in, unsigned *out)
{
    unsigned n = 0;
    for (unsigned i = 0; i < 2; i++) {
        if (acc_used(in, i)) {
            out[n++] = in->acc_src[i][0];
            out[n++] = in->acc_src[i][1];
        }
    }
    for (unsigned i = 0; i < 2; i++) {
        if (in->mul_op == MUL_COMPLEX1 || mul_used(in, i)) {
            out[n++] = in->mul_src[i][0];
            out[n++] = in->mul_src[i][1];
        }
    }
    if (complex_used(in)) {
        out[n++] = in->complex_src;
    }
    if (in->pass_src != SRC_UNUSED) {
        out[n++] = in->pass_src;
        if (in->pass_op == PASS_CLAMP) {
            out[n++] = SRC_LOAD_X;
        }
    }
    return n;
}

/* Number of sources of an instruction that read mul 0 of the instruction `back` (1 or 2) before it. */
static unsigned mul0_reads(const Instr *in, unsigned back)
{
    unsigned srcs[16];
    unsigned n = sources(in, srcs), reads = 0;
    for (unsigned i = 0; i < n; i++) {
        reads += srcs[i] == (back == 1 ? SRC_P1_MUL0 : SRC_P2_MUL0);
    }
    return reads;
}

/* complex2's result may only be read by the next instruction's complex1, as its second source. */
static bool complex2_read_alone(const uint8_t *code, unsigned count, unsigned k, const Instr *in)
{
    for (unsigned c = 0; c < 4; c++) {
        if (in->store_src[c] == STORE_SRC_MUL0) {
            return false;
        }
    }
    if (k + 1 < count) {
        Instr next = decode(code + (k + 1) * MALI_GP_INSTR_SIZE);
        unsigned allowed = next.mul_op == MUL_COMPLEX1 && next.mul_src[0][1] == SRC_P1_MUL0;
        if (mul0_reads(&next, 1) > allowed) {
            return false;
        }
    }
    if (k + 2 < count) {
        Instr after = decode(code + (k + 2) * MALI_GP_INSTR_SIZE);
        if (mul0_reads(&after, 2)) {
            return false;
        }
    }
    return true;
}

static bool check(const uint8_t *code, unsigned count, unsigned attribute_count, unsigned uniform_count,
                  const MaliMemory *mem)
{
    for (unsigned k = 0; k < count; k++) {
        Instr in = decode(code + k * MALI_GP_INSTR_SIZE);
        unsigned srcs[16];
        unsigned n = sources(&in, srcs);
        bool loads = false, attribs = false;
        for (unsigned i = 0; i < n; i++) {
            if (srcs[i] >= SRC_UNKNOWN_0 && srcs[i] < SRC_LOAD_X) {
                say(mem, "vertex shader: instruction %u reads unknown source %u", k, srcs[i]);
                return false;
            }
            loads |= srcs[i] >= SRC_LOAD_X && srcs[i] < SRC_P1_ACC0;
            attribs |= srcs[i] < SRC_REGISTER_X;
        }
        const char *what = NULL;
        if ((acc_used(&in, 0) || acc_used(&in, 1)) && in.acc_op != ACC_ADD) {
            what = "acc operation";
        } else if (in.mul_op != MUL_MUL && in.mul_op != MUL_COMPLEX1 && in.mul_op != MUL_COMPLEX2) {
            what = "mul operation";
        } else if (complex_used(&in) && in.complex_op != COMPLEX_RCP && in.complex_op != COMPLEX_PASS) {
            what = "complex operation";
        } else if (in.pass_src != SRC_UNUSED && in.pass_op != PASS_PASS && in.pass_op != PASS_CLAMP) {
            what = "pass operation";
        } else if (in.branch || in.unknown_1) {
            what = "branch";
        } else if (in.store_temporary[0] || in.store_temporary[1]) {
            what = "temporary store";
        } else if (loads && in.load_offset != LOAD_OFFSET_NONE) {
            what = "load offset";
        }
        if (what) {
            say(mem, "vertex shader: instruction %u, %s not run", k, what);
            return false;
        }
        for (unsigned c = 0; c < 4; c++) {
            if (in.store_src[c] == STORE_SRC_UNKNOWN) {
                say(mem, "vertex shader: instruction %u stores the unknown unit", k);
                return false;
            }
        }
        if (loads && in.load_addr >= uniform_count) {
            say(mem, "vertex shader: instruction %u loads uniform %u of %u", k, in.load_addr, uniform_count);
            return false;
        }
        if (attribs && in.register0_attribute && in.register0_addr >= attribute_count) {
            say(mem, "vertex shader: instruction %u reads attribute %u of %u", k, in.register0_addr, attribute_count);
            return false;
        }
        if (in.mul_op == MUL_COMPLEX2 && !complex2_read_alone(code, count, k, &in)) {
            say(mem, "vertex shader: instruction %u, complex2 result read other than by complex1", k);
            return false;
        }
    }
    return true;
}

/* What a vertex's run carries from one instruction to the next. */
typedef struct {
    float p1[UNITS], p2[UNITS]; /* unit results of the previous instruction and of the one before */
    float register0[4];         /* register 0 of the previous instruction */
    float registers[MALI_GP_REGISTERS][4];
} State;

/* Inputs of one instruction: its register 0 and 1 vectors and its uniform vector. */
typedef struct {
    const float *register0, *register1, *load;
} Reads;

static float source(const State *s, const Reads *r, unsigned src, bool acc_second, bool mul_second)
{
    switch (src) {
    case SRC_ATTRIB_X ... SRC_ATTRIB_X + 3:
        return r->register0[src - SRC_ATTRIB_X];
    case SRC_REGISTER_X ... SRC_REGISTER_X + 3:
        return r->register1[src - SRC_REGISTER_X];
    case SRC_LOAD_X ... SRC_LOAD_X + 3:
        return r->load[src - SRC_LOAD_X];
    case SRC_P1_ACC0:
        return s->p1[UNIT_ACC0];
    case SRC_P1_ACC1:
        return s->p1[UNIT_ACC1];
    case SRC_P1_MUL0:
        return s->p1[UNIT_MUL0];
    case SRC_P1_MUL1:
        return s->p1[UNIT_MUL1];
    case SRC_P1_PASS:
        return s->p1[UNIT_PASS];
    case SRC_IDENT:
        return acc_second ? 0.0f : mul_second ? 1.0f : s->p1[UNIT_COMPLEX];
    case SRC_P2_PASS:
        return s->p2[UNIT_PASS];
    case SRC_P2_ACC0:
        return s->p2[UNIT_ACC0];
    case SRC_P2_ACC1:
        return s->p2[UNIT_ACC1];
    case SRC_P2_MUL0:
        return s->p2[UNIT_MUL0];
    case SRC_P2_MUL1:
        return s->p2[UNIT_MUL1];
    case SRC_P1_ATTRIB_X ... SRC_P1_ATTRIB_X + 3:
        return s->register0[src - SRC_P1_ATTRIB_X];
    default: /* unknown sources are refused by check() */
        return 0.0f;
    }
}

static const unsigned store_unit[] = {UNIT_ACC0, UNIT_ACC1, UNIT_MUL0, UNIT_MUL1, UNIT_PASS, UNITS, UNIT_COMPLEX};

static void step(const Instr *in, State *s, const float (*attributes)[4], unsigned attribute_count,
                 const float (*uniforms)[4], unsigned uniform_count, float (*varyings)[4])
{
    static const float zero[4];
    float register0[4];
    memcpy(register0,
           in->register0_attribute ? (in->register0_addr < attribute_count ? attributes[in->register0_addr] : zero)
                                   : s->registers[in->register0_addr],
           sizeof(register0));
    Reads r = {
        register0,
        s->registers[in->register1_addr],
        in->load_addr < uniform_count ? uniforms[in->load_addr] : zero,
    };
    float out[UNITS + 1] = {0}; /* the last one for the unknown unit, refused by check() */
    for (unsigned i = 0; i < 2; i++) {
        if (acc_used(in, i)) {
            float a = source(s, &r, in->acc_src[i][0], false, false);
            float b = source(s, &r, in->acc_src[i][1], true, false);
            out[UNIT_ACC0 + i] = (in->acc_neg[i][0] ? -a : a) + (in->acc_neg[i][1] ? -b : b);
        }
    }
    if (in->mul_op == MUL_COMPLEX1) {
        out[UNIT_MUL0] = source(s, &r, in->mul_src[0][0], false, false);
    } else {
        for (unsigned i = 0; i < 2; i++) {
            if (mul_used(in, i)) {
                float product = source(s, &r, in->mul_src[i][0], false, false) *
                                source(s, &r, in->mul_src[i][1], false, true);
                out[UNIT_MUL0 + i] = in->mul_neg[i] ? -product : product;
            }
        }
    }
    if (complex_used(in)) {
        float x = source(s, &r, in->complex_src, false, false);
        out[UNIT_COMPLEX] = in->complex_op == COMPLEX_RCP ? 1.0f / x : x;
    }
    if (in->pass_src != SRC_UNUSED) {
        float x = source(s, &r, in->pass_src, false, false);
        out[UNIT_PASS] = in->pass_op == PASS_CLAMP ? fminf(fmaxf(x, r.load[0]), r.load[1]) : x;
    }
    for (unsigned c = 0; c < 4; c++) {
        if (in->store_src[c] == STORE_SRC_NONE) {
            continue;
        }
        unsigned store = c / 2, addr = in->store_addr[store];
        float *target = in->store_varying[store] ? varyings[addr] : s->registers[addr];
        target[c] = out[store_unit[in->store_src[c]]];
    }
    memcpy(s->register0, register0, sizeof(s->register0));
    memcpy(s->p2, s->p1, sizeof(s->p2));
    memcpy(s->p1, out, sizeof(s->p1));
}

bool mali_gp_shader_run(const uint8_t *code, unsigned count, const float (*attributes)[4], unsigned attribute_count,
                        const float (*uniforms)[4], unsigned uniform_count, float (*varyings)[4],
                        const MaliMemory *mem)
{
    if (!check(code, count, attribute_count, uniform_count, mem)) {
        return false;
    }
    State s;
    memset(&s, 0, sizeof(s));
    for (unsigned k = 0; k < count; k++) {
        Instr in = decode(code + k * MALI_GP_INSTR_SIZE);
        step(&in, &s, attributes, attribute_count, uniforms, uniform_count, varyings);
    }
    return true;
}

/* Size field of shader_address and uniforms_address: bits 12-23, as Lima tells these commands apart by their top
 * byte. The buffers of draw() hold the largest. */
#define MALI_GP_MAX_SIZE 0xfffu
_Static_assert(MALI_GP_MAX_SIZE / MALI_GP_INSTR_SIZE <= MALI_GP_MAX_INSTRUCTIONS, "shader buffer");
_Static_assert(MALI_GP_MAX_SIZE / 16 <= MALI_GP_MAX_UNIFORMS, "uniform buffer");

/* VS list state that the commands before a draw set, kept from one draw to the next. */
typedef struct {
    bool shader_set, counts_set, descriptors_set;
    uint32_t shader, shader_size;       /* shader_address: address, bytes */
    unsigned varyings, attributes;      /* varying_attribute_count */
    uint32_t uniforms, uniform_size;    /* uniforms_address: address, bytes (none set: no uniforms) */
    uint32_t descriptors;               /* attributes_address: table of two-word descriptors */
    unsigned descriptor_count;
} Setup;

/* A stream descriptor: address, then stride << 11 | type << 2 | (components - 1) (lima_draw.c). */
typedef struct {
    uint32_t va, stride, type, components;
} Stream;

static uint32_t le32(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static float le_float(const uint8_t *p)
{
    uint32_t word = le32(p);
    float f;
    memcpy(&f, &word, sizeof(f));
    return f;
}

static void put_le_float(uint8_t *p, float f)
{
    uint32_t word;
    memcpy(&word, &f, sizeof(word));
    for (unsigned i = 0; i < 4; i++) {
        p[i] = (uint8_t)(word >> (8 * i));
    }
}

/* 16-bit float of a value, rounded to nearest: too large becomes infinity, too small zero. */
static uint16_t to_half(float f)
{
    uint32_t word;
    memcpy(&word, &f, sizeof(word));
    uint16_t sign = (word >> 16) & 0x8000;
    float size = fabsf(f);
    if (isnan(f)) {
        return sign | 0x7e00;
    }
    if (size >= 65520.0f) {
        return sign | 0x7c00;
    }
    if (size < 0x1p-14f) {
        return sign | (uint16_t)lrintf(size * 0x1p24f);
    }
    int exponent;
    float fraction = frexpf(size, &exponent); /* 0.5 to 1 */
    /* A fraction that rounds up to 2048 carries into the exponent, as it should. */
    return sign | (uint16_t)(((exponent + 13) << 10) + (int)lrintf(fraction * 2048.0f));
}

/* Bytes of one component of a stream, 0 for the types the model does not know. */
static unsigned component_size(uint32_t type)
{
    switch (type) {
    case MALI_GP_TYPE_FLOAT:
    case MALI_GP_TYPE_FIXED:
        return 4;
    case MALI_GP_TYPE_SHORT:
        return 2;
    case MALI_GP_TYPE_UBYTE_NORM:
    case MALI_GP_TYPE_UBYTE_FIXED:
        return 1;
    default:
        return 0;
    }
}

static float read_component(uint32_t type, const uint8_t *p)
{
    switch (type) {
    case MALI_GP_TYPE_FIXED:
        return (float)(int32_t)le32(p) / 65536.0f;
    case MALI_GP_TYPE_SHORT:
        return (float)(int16_t)(p[0] | p[1] << 8);
    case MALI_GP_TYPE_UBYTE_NORM:
        return (float)p[0] / 255.0f;
    case MALI_GP_TYPE_UBYTE_FIXED:
        return (float)p[0] / 256.0f;
    default:
        return le_float(p);
    }
}

static bool read_stream(const Setup *setup, unsigned index, Stream *stream, const MaliMemory *mem)
{
    uint8_t words[8];
    if (!mem->read(mem->opaque, setup->descriptors + 8 * index, words, sizeof(words))) {
        say(mem, "vs list: descriptor %u at 0x%08x not mapped", index, setup->descriptors + 8 * index);
        return false;
    }
    uint32_t packed = le32(words + 4);
    *stream = (Stream){le32(words), packed >> 11, (packed >> 2) & 0x1ff, (packed & 3) + 1};
    return true;
}

/* Streams of a draw: inputs then outputs, each of a type the model reads or writes. */
static bool draw_streams(const Setup *setup, Stream *inputs, Stream *outputs, const MaliMemory *mem)
{
    if (setup->attributes > MALI_GP_ATTRIBUTES || setup->varyings > MALI_GP_VARYINGS ||
        MALI_GP_OUTPUT_DESCRIPTOR + setup->varyings > setup->descriptor_count) {
        say(mem, "vs list: %u attributes and %u varyings, %u descriptors", setup->attributes, setup->varyings,
            setup->descriptor_count);
        return false;
    }
    for (unsigned i = 0; i < setup->attributes; i++) {
        if (!read_stream(setup, i, &inputs[i], mem)) {
            return false;
        }
        if (!component_size(inputs[i].type)) {
            say(mem, "vs list: attribute %u of type 0x%03x not read", i, inputs[i].type);
            return false;
        }
    }
    for (unsigned i = 0; i < setup->varyings; i++) {
        if (!read_stream(setup, MALI_GP_OUTPUT_DESCRIPTOR + i, &outputs[i], mem)) {
            return false;
        }
        if (outputs[i].type != MALI_GP_TYPE_FLOAT && outputs[i].type != MALI_GP_TYPE_HALF &&
            outputs[i].type != MALI_GP_TYPE_POSITION) {
            say(mem, "vs list: varying %u of type 0x%03x not written", i, outputs[i].type);
            return false;
        }
    }
    return true;
}

/* Attribute vectors of one vertex; the components a stream lacks are (0, 0, 0, 1). */
static bool read_attributes(const Setup *setup, const Stream *inputs, unsigned vertex, float (*attributes)[4],
                            const MaliMemory *mem)
{
    for (unsigned i = 0; i < setup->attributes; i++) {
        const Stream *in = &inputs[i];
        unsigned size = component_size(in->type);
        uint8_t bytes[16];
        uint32_t va = in->va + vertex * in->stride;
        if (!mem->read(mem->opaque, va, bytes, size * in->components)) {
            say(mem, "vs list: attribute %u at 0x%08x not mapped", i, va);
            return false;
        }
        for (unsigned c = 0; c < 4; c++) {
            if (c >= in->components) {
                attributes[i][c] = c == 3 ? 1.0f : 0.0f;
            } else {
                attributes[i][c] = read_component(in->type, bytes + size * c);
            }
        }
    }
    return true;
}

static bool write_varyings(const Setup *setup, const Stream *outputs, unsigned vertex, const float (*varyings)[4],
                           const MaliMemory *mem)
{
    for (unsigned i = 0; i < setup->varyings; i++) {
        const Stream *out = &outputs[i];
        unsigned components = out->type == MALI_GP_TYPE_POSITION ? 4 : out->components;
        unsigned size = out->type == MALI_GP_TYPE_HALF ? 2 : 4;
        uint8_t bytes[16];
        for (unsigned c = 0; c < components; c++) {
            if (size == 2) {
                uint16_t half = to_half(varyings[i][c]);
                bytes[2 * c] = half & 0xff;
                bytes[2 * c + 1] = half >> 8;
            } else {
                put_le_float(bytes + 4 * c, varyings[i][c]);
            }
        }
        uint32_t va = out->va + vertex * out->stride;
        if (!mem->write(mem->opaque, va, bytes, size * components)) {
            say(mem, "vs list: varying %u at 0x%08x not mapped", i, va);
            return false;
        }
    }
    return true;
}

/* One draw of the VS list: every vertex through the shader, its varyings written. */
static bool draw(const Setup *setup, unsigned vertices, MaliGpStats *stats, const MaliMemory *mem)
{
    if (!setup->shader_set || !setup->counts_set || !setup->descriptors_set) {
        say(mem, "vs list: draw before its shader, counts or descriptors");
        return false;
    }
    unsigned count = setup->shader_size / MALI_GP_INSTR_SIZE;
    if (!count || setup->shader_size % MALI_GP_INSTR_SIZE) {
        say(mem, "vs list: shader of %u bytes", setup->shader_size);
        return false;
    }
    static uint8_t code[MALI_GP_MAX_INSTRUCTIONS * MALI_GP_INSTR_SIZE];
    static uint8_t uniform_bytes[MALI_GP_MAX_UNIFORMS * 16];
    static float uniforms[MALI_GP_MAX_UNIFORMS][4];
    unsigned uniform_count = setup->uniform_size / 16;
    if (!mem->read(mem->opaque, setup->shader, code, setup->shader_size)) {
        say(mem, "vs list: shader at 0x%08x not mapped", setup->shader);
        return false;
    }
    if (uniform_count && !mem->read(mem->opaque, setup->uniforms, uniform_bytes, uniform_count * 16)) {
        say(mem, "vs list: uniforms at 0x%08x not mapped", setup->uniforms);
        return false;
    }
    for (unsigned i = 0; i < uniform_count * 4; i++) {
        uniforms[i / 4][i % 4] = le_float(uniform_bytes + 4 * i);
    }
    Stream inputs[MALI_GP_ATTRIBUTES], outputs[MALI_GP_VARYINGS];
    if (!draw_streams(setup, inputs, outputs, mem)) {
        return false;
    }
    for (unsigned v = 0; v < vertices; v++) {
        float attributes[MALI_GP_ATTRIBUTES][4], varyings[MALI_GP_VARYINGS][4] = {{0}};
        if (!read_attributes(setup, inputs, v, attributes, mem) ||
            !mali_gp_shader_run(code, count, (const float(*)[4])attributes, setup->attributes,
                                (const float(*)[4])uniforms, uniform_count, varyings, mem) ||
            !write_varyings(setup, outputs, v, (const float(*)[4])varyings, mem)) {
            return false;
        }
        stats->vertices++;
    }
    return true;
}

MaliGpStats mali_gp_run_vs(const uint32_t *regs, const MaliMemory *mem)
{
    MaliGpStats stats = {0};
    Setup setup = {0};
    uint32_t va = regs[MALI_GP_VSCL_START / 4], end = regs[MALI_GP_VSCL_END / 4];
    while (va != end) {
        if (stats.commands == MALI_GP_MAX_COMMANDS) {
            say(mem, "vs list: no end within %u commands", MALI_GP_MAX_COMMANDS);
            return stats;
        }
        uint8_t bytes[8];
        if (!mem->read(mem->opaque, va, bytes, sizeof(bytes))) {
            say(mem, "vs list: 0x%08x not mapped", va);
            return stats;
        }
        stats.commands++;
        uint32_t first = le32(bytes), second = le32(bytes + 4);
        uint32_t next = va + 8;
        if (!(second & 0xffff0000u)) {
            unsigned vertices = first >> 24 | (second & 0xff) << 8;
            if ((first || second) && vertices) {
                if (draw(&setup, vertices, &stats, mem)) {
                    stats.draws++;
                } else {
                    stats.skipped++;
                }
            }
        } else if ((second & 0xff0000ffu) == 0x10000042u) {
            setup.varyings = ((first & 0x00ffffff) >> 8) + 1;
            setup.attributes = (first >> 24) + 1;
            setup.counts_set = true;
        } else if ((second & 0xff0000ffu) == 0x20000000u) {
            setup.descriptors = first;
            setup.descriptor_count = (second & 0x0fffffff) >> 17;
            setup.descriptors_set = true;
        } else if (second >> 24 == 0x30) {
            setup.uniforms = first;
            setup.uniform_size = (second >> 12) & MALI_GP_MAX_SIZE;
        } else if (second >> 24 == 0x40) {
            setup.shader = first;
            setup.shader_size = (second >> 12) & MALI_GP_MAX_SIZE;
            setup.shader_set = true;
        } else if (second >> 28 == 0xf) {
            next = first;
        } else if ((second & 0xff0000feu) != 0x10000040u && second >> 24 != 0x50 && second >> 24 != 0x60 &&
                   second >> 24 != 0x70) {
            /* Left alone above: shader_info (the size is shader_address's), unknown1, semaphores, unknown2, and
             * 0x70, which the unit's library puts after each draw (its target looks like a list of its own). */
            say(mem, "vs list: unknown command 0x%08x 0x%08x at 0x%08x", second, first, va);
            return stats;
        }
        va = next;
    }
    stats.ended = true;
    return stats;
}
