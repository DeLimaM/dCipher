#!/bin/sh
# Builds lima_disasm, the shader disassembler of Mesa's Lima driver (MIT), from a Mesa source tree, without the NIR
# compiler it is normally built with: a stand-in for ir/lima_ir.h declares the few types the GP and PP
# disassemblers' headers name, and two stubs replace ralloc (lima_disasm allocates one buffer).
#   vm/build_lima_disasm.sh [MESA_SRC [BUILD]]
# Defaults: ~/.cache/voiture-ecu/telechargements/mesa/mesa-24.3.4 (release tarball, unpacked) and
# ~/.cache/voiture-ecu/lima-disasm, where the tests look for lima_disasm.
set -eu

mesa=${1:-$HOME/.cache/voiture-ecu/telechargements/mesa/mesa-24.3.4}
build=${2:-$HOME/.cache/voiture-ecu/lima-disasm}
lima=$mesa/src/gallium/drivers/lima

[ -f "$lima/standalone/lima_disasm.c" ] || { echo "no Mesa source tree with the Lima driver in $mesa" >&2; exit 1; }
mkdir -p "$build/shim/ir"

cat > "$build/shim/ir/lima_ir.h" <<'H'
/* Stand-in for lima_ir.h: the disassemblers use none of the NIR compiler, their headers only name its types. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "util/bitset.h"
typedef struct nir_shader nir_shader;
typedef struct nir_def nir_def;
typedef struct nir_block nir_block;
typedef struct nir_alu_instr nir_alu_instr;
typedef struct nir_intrinsic_instr nir_intrinsic_instr;
typedef struct nir_load_const_instr nir_load_const_instr;
typedef struct nir_tex_instr nir_tex_instr;
typedef struct nir_jump_instr nir_jump_instr;
typedef struct nir_loop nir_loop;
typedef struct nir_if nir_if;
struct lima_vs_compiled_shader;
struct lima_fs_compiled_shader;
struct util_debug_callback;
/* Named by an inline helper of ppir.h that the disassembler does not call; the values do not matter. */
typedef enum { FRAG_RESULT_DEPTH, FRAG_RESULT_COLOR, FRAG_RESULT_DATA0 } gl_frag_result;
H

cat > "$build/stubs.c" <<'C'
#include <stdint.h>
#include <stdlib.h>
/* lima_disasm allocates and frees one buffer. */
void *ralloc_size(const void *ctx, size_t size) { (void)ctx; return malloc(size); }
void ralloc_free(void *ptr) { free(ptr); }
/* half_float.c links against the float-to-half direction, which the disassembler never takes. */
uint16_t _mesa_float_to_half_rtz_slow(float val) { (void)val; abort(); }
C

flags="-O1 -w -DUTIL_ARCH_LITTLE_ENDIAN=1 -DUTIL_ARCH_BIG_ENDIAN=0 -DHAVE_PTHREAD -DHAVE_TIMESPEC_GET
    -DHAVE_STRUCT_TIMESPEC -I $build/shim -I $mesa/src -I $mesa/src/util -I $mesa/include -I $mesa/src/gallium/include
    -I $lima -I $lima/ir/gp -I $lima/ir/pp"
cd "$build"
# shellcheck disable=SC2086 # flags is a list of words
{
    cc -c $flags "$lima/ir/gp/disasm.c" -o gp.o
    cc -c $flags "$lima/ir/pp/disasm.c" -o pp.o
    cc -c $flags "$lima/standalone/lima_disasm.c" -o main.o
    cc -c $flags "$mesa/src/util/half_float.c" -o half.o
    cc -c -O1 stubs.c -o stubs.o
}
cc -o lima_disasm gp.o pp.o main.o half.o stubs.o -lm
echo "$build/lima_disasm"
