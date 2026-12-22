/*
 * Mali-200 GP (MaliGP2) vertex shader: its command list is walked and each draw's vertices are run through the vertex
 * shader, whose outputs are written to memory. No QEMU dependency, so that it is tested on the host
 * (tests/medianav_host/mali_gp_test.c); medianav.c gives it the GPU's view of memory through the Mali MMU.
 *
 * Command and instruction encodings: Mesa's Lima driver (lima_parser.c for the VS commands, lima_draw.c for the
 * attribute descriptors, ir/gp/codegen.h and disasm.c for the instruction fields and sources).
 */
#ifndef MALI_GP_H
#define MALI_GP_H

#include "mali_memory.h"

#include <stdbool.h>
#include <stdint.h>

/* GP registers that mali_gp_run_vs reads: start and end of the VS command list. */
#define MALI_GP_VSCL_START 0x00
#define MALI_GP_VSCL_END 0x04
#define MALI_GP_REGS 2

/* Commands read before a list is taken for one that never reaches its end. */
#define MALI_GP_MAX_COMMANDS (1u << 16)
/* Branch targets have 9 bits, so a shader is at most 512 instructions of 16 bytes. */
#define MALI_GP_INSTR_SIZE 16
#define MALI_GP_MAX_INSTRUCTIONS 512
/* Uniform vectors that an instruction can address (9 bits). */
#define MALI_GP_MAX_UNIFORMS 512
#define MALI_GP_ATTRIBUTES 16
#define MALI_GP_VARYINGS 16
/* The attributes_address table holds the input streams, then one descriptor per varying from this entry on. */
#define MALI_GP_OUTPUT_DESCRIPTOR 16
#define MALI_GP_REGISTERS 16

/* Attribute and output descriptor types, as lima_draw.c packs them (bits 2-10 of the descriptor's second word). */
#define MALI_GP_TYPE_FLOAT 0x000
#define MALI_GP_TYPE_HALF 0x003     /* 16-bit float */
#define MALI_GP_TYPE_SHORT 0x004
#define MALI_GP_TYPE_UBYTE_NORM 0x009 /* 0 to 255 for 0 to 1 */
#define MALI_GP_TYPE_POSITION 0x008 /* gl_Position: four floats, whatever the component count says */
/* Fixed point: the number of fractional bits above the type of the integer, in bits 4-8. */
#define MALI_GP_TYPE_UBYTE_FIXED 0x087 /* unsigned bytes with 8, as the unit's library passes normalized bytes */
#define MALI_GP_TYPE_FIXED 0x101       /* 16.16 */

typedef struct MaliGpStats {
    unsigned commands; /* commands read, continues included */
    unsigned draws;    /* draws whose vertices were run and written */
    unsigned vertices; /* vertices run, over all draws */
    unsigned skipped;  /* draws left out: state missing, unsupported instruction or format, unmapped memory */
    bool ended;        /* the list reached the end address of the GP registers */
} MaliGpStats;

/* One vertex through a shader of count instructions (16 bytes each, as in memory): attributes and uniforms in,
 * varyings out. False, with one line logged, at the first field the model does not run; nothing is guaranteed in
 * varyings then. Uniform vectors past uniform_count are refused, as are attributes past attribute_count. */
bool mali_gp_shader_run(const uint8_t *code, unsigned count, const float (*attributes)[4], unsigned attribute_count,
                        const float (*uniforms)[4], unsigned uniform_count, float (*varyings)[4],
                        const MaliMemory *mem);

/* Runs the VS command list of a GP job (regs: MALI_GP_REGS words of the GP bank) against mem. */
MaliGpStats mali_gp_run_vs(const uint32_t *regs, const MaliMemory *mem);

#endif
