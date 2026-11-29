/*
 * Mali-200 PP fragment shader: the program, fragment uniforms and textures that a render state (RSW) names are read
 * once per draw (mali_fs_load), then the program runs once per fragment (mali_fs_run). No QEMU dependency, so that
 * it is tested on the host (tests/medianav_host/mali_fs_test.c); mali_pp.c calls it for each pixel a triangle
 * covers.
 *
 * Instruction format as Lima's ir/pp/codegen.h describes it: a control word (size in words, stop, fields present),
 * then the fields present, packed bit after bit in a fixed order. The model runs only what the fragment shaders of
 * nngnavi.exe and gltest.exe use:
 *   - varying load, immediate source, no perspective, a vec4 or the xy of a vec2, into a register or (dest 15)
 *     straight to the sampler as its coordinates;
 *   - 2D texture load from those coordinates, without offset or LOD bias;
 *   - vec4 uniform load, without offset;
 *   - vec4 multiply (op 0) and vec4 accumulator move (op 0x1f), on registers and the texture, uniform and constant
 *     pipeline registers, with swizzles, absolute values and negation, without output modifier;
 *   - scalar accumulator move (float acc, op 0x1f) of one component of the same sources into one register
 *     component, with absolute value and negation, without output modifier or input from the scalar multiplier;
 *   - the first vec4 of constants (const0, four 16-bit floats), read as a pipeline register.
 * Everything else is refused at load time with the reason, so that a draw is left out rather than drawn wrong.
 *
 * Render state words (Lima's lima_render_state): 9 the shader address with the first instruction's size in its low
 * 5 bits, 11 the address of a table whose first word is the address of the fragment uniforms (16-bit floats) with
 * the size code c in its low 4 bits (8 << c bytes), 12 a table of texture descriptor addresses, 13 (aux0) the
 * sampler count in bits 14 to 19.
 *
 * Textures: Lima's lima_tex_desc. Formats BGR 565 (0x0e) and RGBA 8888 (0x16, swap_r_b set: R, G, B, A in memory),
 * layout 3 (16 x 16 blocks, row after row; inside a block, the texel at (x, y) is number
 * sum over bit i of ((x_i ^ y_i) << 2i | y_i << (2i + 1)), as Panfrost's u-interleaved tiling), 2D, nearest or
 * linear filtering (the same both ways), clamp to edge, one level. Linear filtering weighs the four texels around
 * the sample point in single precision; the hardware's weights are not documented.
 */
#ifndef MALI_FS_H
#define MALI_FS_H

#include "mali_memory.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define MALI_RSW_WORDS 16
#define MALI_RSW_SHADER 9
#define MALI_RSW_UNIFORMS 11
#define MALI_RSW_TEXTURES 12
#define MALI_RSW_AUX0 13

#define MALI_FS_REGS 12
#define MALI_FS_MAX_INSTRS 64
#define MALI_FS_MAX_UNIFORMS 64 /* vec4 of 16-bit floats, size code 6 (512 bytes); larger tables are refused */
#define MALI_FS_MAX_TEXTURES 4
#define MALI_FS_MAX_VARYINGS 1

#define MALI_TEX_BGR_565 0x0e
#define MALI_TEX_RGBA_8888 0x16
#define MALI_TEX_LAYOUT_BLOCKS 3

typedef struct MaliFsSource {
    unsigned reg; /* 0-11 a register; pipeline registers: 12 const0, 14 texture, 15 uniform */
    uint8_t swizzle;
    bool absolute, negate;
} MaliFsSource;

typedef struct MaliFsVecOp {
    bool present;
    MaliFsSource arg[2];
    unsigned dest, mask;
} MaliFsVecOp;

/* A scalar operation: register and component are reg >> 2 and reg & 3, for the source and the dest. */
typedef struct MaliFsScalarOp {
    bool present;
    unsigned source, dest;
    bool absolute, negate;
} MaliFsScalarOp;

typedef struct MaliFsInstr {
    bool varying;
    unsigned varying_index, varying_components, varying_dest, varying_mask;
    bool sampler;
    unsigned sampler_index;
    bool uniform;
    unsigned uniform_index;
    MaliFsVecOp mul, acc;  /* vec4 multiply (mul), vec4 accumulator move (acc) */
    MaliFsScalarOp scalar; /* float accumulator move */
    bool constant;
    float constant0[4];
} MaliFsInstr;

typedef struct MaliTexture {
    uint32_t texels;
    unsigned format, width, height;
    bool linear; /* linear filtering (else nearest) */
} MaliTexture;

typedef struct MaliFsDraw {
    MaliFsInstr code[MALI_FS_MAX_INSTRS];
    unsigned count;
    float uniforms[MALI_FS_MAX_UNIFORMS][4];
    unsigned uniform_count;
    MaliTexture textures[MALI_FS_MAX_TEXTURES];
    unsigned texture_count;
} MaliFsDraw;

/* Reads the program, uniforms and textures of the render state rsw (MALI_RSW_WORDS words) for a draw with
 * varying_count varyings. False when one of them is not mapped or not modelled, with the reason in why. */
bool mali_fs_load(MaliFsDraw *draw, const uint32_t *rsw, unsigned varying_count, const MaliMemory *mem, char *why,
                  size_t why_len);

/* Runs the program for one fragment whose interpolated varyings are given; leaves register colour_reg's value in
 * out (RGBA, not clamped). False when a texel is not mapped, with the reason in why. */
bool mali_fs_run(const MaliFsDraw *draw, const float (*varyings)[4], unsigned colour_reg, const MaliMemory *mem,
                 float out[4], char *why, size_t why_len);

/* The texture sampled at (u, v), RGBA from 0 to 1, nearest or linear, coordinates clamped to the edge. False when
 * a texel is not mapped. */
bool mali_texture_fetch(const MaliTexture *texture, float u, float v, const MaliMemory *mem, float out[4]);

/* A 16-bit float (IEEE half precision) as a float. */
float mali_half_to_float(uint16_t half);

#endif
