# MediaNav programs: Windows CE MIPS builds for the unit, x86-64 builds of the same sources for Wine.
#   make                 both builds of every program
#   make run-hello       hello.exe for MIPS, run in QEMU with emulated imports (tools/cerun.py); same for the others
#   make key             programs and probe.dat gathered in BUILD/key, ready to copy to the root of the USB key;
#                        the program named by HOOK (default dump) is also copied as ULC2_recovery.exe, the name
#                        the unit's launcher starts: make key HOOK=winprobe; the programs of VM_PROGRAMS never go
#                        on the key; values.txt holds one demo record for dash.exe
# Output goes outside the synced tree: BUILD (default ~/.cache/voiture-ecu/medianav-build).
# DEFINES adds compiler options, for a build with other constants (tests): make DEFINES=-DRUN_TICKS=30

BUILD ?= $(HOME)/.cache/voiture-ecu/medianav-build
CLANG ?= clang-20
LLD_LINK ?= lld-link-20
DLLTOOL ?= llvm-dlltool-20
PYTHON ?= python3

UNIT_PROGRAMS := hello selftest probe dump winprobe dash
# For the virtual unit only: micomtest writes MICOM items, which on the unit would reach the real microcontroller;
# disktest checks the eMMC model with a large file; gltest renders test scenes through the unit's GPU
# libraries and enables the screen plane without sharing it with the navigation, as dash does (gl.h).
VM_PROGRAMS := micomtest disktest gltest
PROGRAMS := $(UNIT_PROGRAMS) $(VM_PROGRAMS)
# For Wine only: drawtest draws the tabs without a window, by zones, whole and as the GPU does, and compares them.
DESKTOP_PROGRAMS := drawtest
HOOK ?= dump
# Objects linked into every program, and extra objects of one program (EXTRA_<program>).
COMMON := log
EXTRA_selftest := selftest_data
EXTRA_probe := probe_registry out
EXTRA_dump := probe_registry out
TABS := drive drive_view drive_draw stats_view stats_draw debug_view debug_draw paint tabbar mesh glyphs trig
EXTRA_dash := values home $(TABS) gpu gl
EXTRA_drawtest := $(TABS) raster
EXTRA_gltest := gl
# Stack reserve of a program's main thread, instead of 64 KB: the unit's GL library compiles shaders on it at run time
# (nngnavi.exe, on the same library, reserves 2 MB).
STACK_gltest := 0x100000
STACK_dash := 0x100000
CFLAGS := -O2 -ffreestanding -fno-builtin -fno-stack-protector -fno-common -Wall -Wextra -Werror -Iinclude $(DEFINES)
# clang 20 writes MIPS jump tables as gp-relative words, which COFF cannot encode: it aborts from -O1 on a dense
# switch. Without jump tables a switch becomes a chain of comparisons.
MIPS_FLAGS := --target=mipsel-windows-msvc -march=mips32 -msoft-float -fno-jump-tables -DUNDER_CE
DESKTOP_FLAGS := --target=x86_64-pc-windows-msvc -mno-stack-arg-probe
DESKTOP_LIBS := kernel32 user32 gdi32 advapi32 ntdll

.PHONY: all mips desktop key clean $(addprefix run-,$(PROGRAMS))

all: mips desktop
mips: $(PROGRAMS:%=$(BUILD)/mips/%.exe)
desktop: $(patsubst %,$(BUILD)/desktop/%.exe,$(DESKTOP_PROGRAMS)) $(PROGRAMS:%=$(BUILD)/desktop/%.exe)

HEADERS := include/wince.h src/app.h src/log.h src/out.h src/probe_registry.h src/values.h src/home.h src/drive.h \
	src/drive_view.h src/drive_draw.h src/paint.h src/tabbar.h src/stats_view.h src/stats_draw.h src/debug_view.h \
	src/debug_draw.h src/mesh.h src/glyphs.h src/trig.h src/gpu.h src/gl.h src/raster.h
objects = $(addprefix $(BUILD)/$(1)/,$(addsuffix .obj,$(2) $(EXTRA_$(2)) $(COMMON)))

.SECONDEXPANSION:

$(BUILD)/mips/%.obj: src/%.c $(HEADERS) | $(BUILD)/mips
	$(CLANG) $(MIPS_FLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/mips/%.exe: $$(call objects,mips,$$*) $(BUILD)/mips/entry_ce.obj tools/pelink.py tools/coredll-528.txt
	$(PYTHON) -I tools/pelink.py -o $@ $(if $(STACK_$*),--stack $(STACK_$*)) $(filter %.obj,$^)

$(BUILD)/desktop/%.obj: src/%.c $(HEADERS) | $(BUILD)/desktop
	$(CLANG) $(DESKTOP_FLAGS) $(CFLAGS) -c $< -o $@

$(BUILD)/desktop/%.lib: desktop/%.def | $(BUILD)/desktop
	$(DLLTOOL) -m i386:x86-64 -d $< -l $@

$(BUILD)/desktop/%.exe: $$(call objects,desktop,$$*) $(BUILD)/desktop/entry_desktop.obj \
		$(DESKTOP_LIBS:%=$(BUILD)/desktop/%.lib)
	$(LLD_LINK) /nologo /nodefaultlib /subsystem:windows /entry:WinMainCRTStartup /out:$@ $^

$(BUILD)/mips $(BUILD)/desktop:
	mkdir -p $@

# Messages and windows of other programs given to one program in QEMU (default: one tap).
RUN_dash := --waits --timer  # it stays running: the run ends once it waits
RUN_winprobe := --scenes --messages 'timer*6,tap:200:30,tap:10:30,timer*2,tap:400:240,timer*14,tap:700:30'

$(addprefix run-,$(PROGRAMS)): run-%: $(BUILD)/mips/%.exe $(BUILD)/probe.dat
	$(PYTHON) -I tools/cerun.py --module-path '\MD\$*.exe' --file '$(BUILD)/probe.dat=\MD\probe.dat' $(RUN_$*) $<

# Read-timing data for the probe: 2 MiB of 512-byte sectors, each starting with its index (little endian).
$(BUILD)/probe.dat: | $(BUILD)/mips
	$(PYTHON) -I -c 'import struct,sys; sys.stdout.buffer.write(b"".join(struct.pack("<I", i) + bytes([0xA5]) * 508 for i in range(4096)))' > $@

key: mips $(BUILD)/probe.dat
	$(if $(filter $(HOOK),$(UNIT_PROGRAMS)),,$(error HOOK=$(HOOK) is not one of UNIT_PROGRAMS))
	mkdir -p $(BUILD)/key
	cp $(UNIT_PROGRAMS:%=$(BUILD)/mips/%.exe) $(BUILD)/probe.dat $(BUILD)/key/
	cp $(BUILD)/mips/$(HOOK).exe $(BUILD)/key/ULC2_recovery.exe
	$(PYTHON) -I tools/values_file.py write $(BUILD)/key/values.txt

clean:
	rm -rf $(BUILD)
