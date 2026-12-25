# Simulated firmware: the code of firmware/main, unchanged, built for the host over a simulated FreeRTOS and fake
# ESP-IDF (idf/). Objects outside Nextcloud.
#   make            build test_kernel and sim_trip
#   make test       run the kernel self-test
#   make coverage   lines of firmware/main run by sim_trip since its gcov data was last cleared, file by file
#   make build-dir  the build directory of this copy, for the Python tests
# One build directory per copy of the repository (the deployment's copy included): make only compares dates, and would
# otherwise run binaries built from another copy's sources.
TREE := $(shell printf '%s' '$(abspath ../../..)' | sha256sum | cut -c1-12)
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-sim/$(TREE)
FW := $(abspath ../..)
MAIN := $(FW)/main
COMP := $(FW)/components
KEY := $(abspath ../../../medianav/key)
PY := $(abspath ../../../.venv/bin/python)

# Modules of firmware/main built here; the others are replaced by sim_fakes.c or not built.
MAIN_SIM := archive auto_config auto_mode auto_net board_can board_net board_ota board_settings board_storage board_sys board_tunnel board_usb \
            cpu_load main medianav_key nas_config ota poll_plan reset_info sleep_mode machine usb_service wake_log
CORES := $(COMP)/tripcore/tripcore.c $(COMP)/tripcore/tcarchive.c $(COMP)/tripcore/tripnet.c \
         $(COMP)/tripcore/tripconf.c $(COMP)/tripcore/tripheap.c $(COMP)/tripcore/tripsleep.c $(COMP)/tripcore/tripota.c \
         $(COMP)/tripcore/tripusb.c $(COMP)/tripcore/tripcpu.c $(COMP)/tripcore/tripstate.c $(COMP)/tripcore/tripwake.c $(COMP)/slcan/slcan.c \
         $(COMP)/stopstart/stopstart.c
# The MediaNav key (medianav/key) and its decoding, unchanged: built with the board's flags, outside main/'s count.
KEY_SRCS := $(KEY)/key_usb.c $(KEY)/key_bus.c $(KEY)/core/keydisk.c $(KEY)/core/probe.c $(KEY)/core/record.c \
            $(KEY)/core/keylive.c $(COMP)/buslink/buslink.c $(COMP)/livecore/livecore.c
SIM := sim_kernel.c sim_idf.c sim_boot.c sim_bus.c sim_net.c sim_usb.c sim_fakes.c

INCLUDES := -I$(abspath idf) -I$(abspath .) -I$(MAIN) -I$(COMP)/slcan/include -I$(COMP)/tripcore/include \
            -I$(COMP)/stopstart/include \
            -I$(COMP)/livecore/include -I$(COMP)/buslink/include -I$(KEY) -I$(KEY)/core
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
BASE := -std=c11 -D_GNU_SOURCE -O0 -g $(SANITIZE) $(INCLUDES)
# The simulation's own code is held to the host tests' warnings; the board's code to its own build's (-Wall -Wextra):
# a warning there cannot be fixed without touching the board.
STRICT := -Wall -Wextra -Werror -Wconversion -Wno-sign-conversion
BOARD := -Wall -Wextra --coverage
# The key's decoding as the board computes it (no fused multiply-add), as its host tests build it; GNU C as ESP-IDF
# builds it (asm labels).
KEY_FLAGS := -std=gnu11 -Wall -Wextra -ffp-contract=off

MAIN_OBJS := $(MAIN_SIM:%=$(BUILD)/main/%.o)
CORE_OBJS := $(patsubst $(COMP)/%.c,$(BUILD)/cores/%.o,$(CORES))
SIM_OBJS := $(SIM:%.c=$(BUILD)/sim/%.o)
KEY_OBJS := $(patsubst $(abspath ../../..)/%.c,$(BUILD)/key/%.o,$(KEY_SRCS))
HEADERS := $(wildcard idf/*.h idf/*/*.h *.h $(MAIN)/*.h $(COMP)/*/include/*.h $(KEY)/*.h $(KEY)/core/*.h)

.PHONY: all test coverage clean build-dir
all: $(BUILD)/test_kernel $(BUILD)/sim_trip

$(BUILD)/main/%.o: $(MAIN)/%.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(BOARD) -c $< -o $@

$(BUILD)/cores/%.o: $(COMP)/%.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(STRICT) -c $< -o $@

$(BUILD)/key/%.o: $(abspath ../../..)/%.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(KEY_FLAGS) -c $< -o $@

$(BUILD)/sim/%.o: %.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(STRICT) -c $< -o $@

$(BUILD)/sim_trip: $(MAIN_OBJS) $(CORE_OBJS) $(KEY_OBJS) $(SIM_OBJS) $(BUILD)/sim/sim_trip.o
	$(CC) $(SANITIZE) --coverage $^ -o $@ -lpthread -lcrypto -lz -lm

$(BUILD)/test_kernel: $(BUILD)/sim/sim_kernel.o $(BUILD)/sim/test_kernel.o
	$(CC) $(SANITIZE) $^ -o $@ -lpthread

test: $(BUILD)/test_kernel
	$(BUILD)/test_kernel

coverage:
	$(PY) $(FW)/tools/sim_coverage.py $(BUILD)/main $(MAIN)

clean:
	rm -rf $(BUILD)

build-dir:
	@echo $(BUILD)
