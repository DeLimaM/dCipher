#!/bin/sh
# Adds the MediaNav machine to a QEMU source tree and builds qemu-system-mipsel.
#   vm/build.sh [QEMU_SRC [QEMU_BUILD]]
# Defaults: ~/.cache/voiture-ecu/qemu-src (QEMU 8.2.2 release) and ~/.cache/voiture-ecu/qemu-build.
# The build directory is configured on first use, and again when it lacks the display options: mipsel-softmmu
# only, no optional features but pixman, PNG and VNC (screen dumps and a live view of the LCD).
set -eu

here=$(cd "$(dirname "$0")" && pwd)
src=${1:-$HOME/.cache/voiture-ecu/qemu-src}
build=${2:-$HOME/.cache/voiture-ecu/qemu-build}

[ -f "$src/hw/mips/meson.build" ] || { echo "no QEMU source tree in $src" >&2; exit 1; }

# Copy only when the content differs, so that ninja does not rebuild for nothing.
cmp -s "$here/medianav.c" "$src/hw/mips/medianav.c" || cp "$here/medianav.c" "$src/hw/mips/medianav.c"

grep -q 'CONFIG_MEDIANAV' "$src/hw/mips/meson.build" ||
    printf "mips_ss.add(when: 'CONFIG_MEDIANAV', if_true: files('medianav.c'))\n" >> "$src/hw/mips/meson.build"
grep -q '^config MEDIANAV' "$src/hw/mips/Kconfig" ||
    printf '\nconfig MEDIANAV\n    bool\n' >> "$src/hw/mips/Kconfig"
grep -q 'CONFIG_MEDIANAV' "$src/configs/devices/mipsel-softmmu/default.mak" ||
    printf 'CONFIG_MEDIANAV=y\n' >> "$src/configs/devices/mipsel-softmmu/default.mak"

if [ ! -f "$build/build.ninja" ] || ! grep -q '^#define CONFIG_VNC$' "$build/config-host.h"; then
    mkdir -p "$build"
    (cd "$build" && "$src/configure" --target-list=mipsel-softmmu --without-default-features --enable-tcg \
        --enable-fdt=internal --enable-pixman --enable-png --enable-vnc --disable-docs --disable-tools --disable-werror)
fi
ninja -C "$build" qemu-system-mipsel
