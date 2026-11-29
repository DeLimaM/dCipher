#!/bin/sh
# Adds the MediaNav machine to a QEMU source tree and builds qemu-system-mipsel.
#   vm/build.sh [QEMU_SRC [QEMU_BUILD]]
# Defaults: ~/.cache/voiture-ecu/qemu-src (QEMU 8.2.2 release) and ~/.cache/voiture-ecu/qemu-build.
# The build directory is configured on first use, and again when it lacks an option asked for: mipsel-softmmu
# only, no optional features but pixman, PNG and VNC (screen dumps and a live view of the LCD), and libusb when
# its development package is installed (usb-host: a real USB device handed to the virtual unit).
set -eu

here=$(cd "$(dirname "$0")" && pwd)
src=${1:-$HOME/.cache/voiture-ecu/qemu-src}
build=${2:-$HOME/.cache/voiture-ecu/qemu-build}

[ -f "$src/hw/mips/meson.build" ] || { echo "no QEMU source tree in $src" >&2; exit 1; }

# Copy only when the content differs, so that ninja does not rebuild for nothing.
for file in medianav.c mali_memory.h mali_fs.c mali_fs.h mali_gp.c mali_gp.h mali_plbu.c mali_plbu.h mali_pp.c mali_pp.h; do
    cmp -s "$here/$file" "$src/hw/mips/$file" || cp "$here/$file" "$src/hw/mips/$file"
done

# QEMU fixes the machine depends on, each applied once (a patch that reverses cleanly is already in).
for patch_file in "$here"/qemu-*.patch; do
    patch -d "$src" -p1 -R -s -f --dry-run < "$patch_file" >/dev/null 2>&1 || patch -d "$src" -p1 -N -s < "$patch_file"
done

# The machine's line in meson.build, replaced when an older one lists other sources.
sources="mips_ss.add(when: 'CONFIG_MEDIANAV', if_true: files('medianav.c', 'mali_gp.c', 'mali_plbu.c', 'mali_pp.c', 'mali_fs.c'))"
if ! grep -qxF "$sources" "$src/hw/mips/meson.build"; then
    sed -i '/CONFIG_MEDIANAV/d' "$src/hw/mips/meson.build"
    printf '%s\n' "$sources" >> "$src/hw/mips/meson.build"
fi
# The machine's Kconfig entry (last in the file), replaced when an older one lacks the USB controllers.
if ! grep -A3 '^config MEDIANAV$' "$src/hw/mips/Kconfig" | grep -q 'select USB_OHCI$'; then
    sed -i '/^config MEDIANAV$/,$d' "$src/hw/mips/Kconfig"
    printf '\nconfig MEDIANAV\n    bool\n    select USB_EHCI_SYSBUS\n    select USB_OHCI\n' >> "$src/hw/mips/Kconfig"
fi
grep -q 'CONFIG_MEDIANAV' "$src/configs/devices/mipsel-softmmu/default.mak" ||
    printf 'CONFIG_MEDIANAV=y\n' >> "$src/configs/devices/mipsel-softmmu/default.mak"

libusb=
pkg-config --exists libusb-1.0 2>/dev/null && libusb=--enable-libusb
if [ ! -f "$build/build.ninja" ] || ! grep -q '^#define CONFIG_VNC$' "$build/config-host.h" ||
    { [ -n "$libusb" ] && ! grep -q '^#define CONFIG_USB_LIBUSB$' "$build/config-host.h"; }; then
    mkdir -p "$build"
    # shellcheck disable=SC2086
    (cd "$build" && "$src/configure" --target-list=mipsel-softmmu --without-default-features --enable-tcg \
        --enable-fdt=internal --enable-pixman --enable-png --enable-vnc $libusb --disable-docs --disable-tools \
        --disable-werror)
fi
ninja -C "$build" qemu-system-mipsel
