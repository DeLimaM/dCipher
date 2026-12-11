# Simulated firmware: the code of firmware/main, unchanged, built for the host over a simulated FreeRTOS and fake
# ESP-IDF (idf/). Objects outside Nextcloud.
#   make            build test_kernel and sim_trip
#   make test       run the kernel self-test
#   make coverage   lines of firmware/main run by sim_trip since its gcov data was last cleared, file by file
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-sim
FW := $(abspath ../..)
MAIN := $(FW)/main
COMP := $(FW)/components
PY := $(abspath ../../../.venv/bin/python)

# Modules of firmware/main built here; the others are replaced by sim_fakes.c or not built.
MAIN_SIM := archive auto_config auto_mode auto_net can_node nas_config ota poll_plan reset_info sleep_mode status_led \
            tailnet
CORES := $(COMP)/tripcore/tripcore.c $(COMP)/tripcore/tcarchive.c $(COMP)/tripcore/tripnet.c \
         $(COMP)/tripcore/tripconf.c $(COMP)/tripcore/tripheap.c $(COMP)/tripcore/tripsleep.c $(COMP)/tripcore/tripota.c \
         $(COMP)/slcan/slcan.c
SIM := sim_kernel.c sim_idf.c sim_boot.c sim_bus.c sim_net.c sim_fakes.c

INCLUDES := -I$(abspath idf) -I$(abspath .) -I$(MAIN) -I$(COMP)/slcan/include -I$(COMP)/tripcore/include \
            -I$(COMP)/livecore/include -I$(COMP)/buslink/include
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
BASE := -std=c11 -D_GNU_SOURCE -O0 -g $(SANITIZE) $(INCLUDES)
# The simulation's own code is held to the host tests' warnings; the board's code to its own build's (-Wall -Wextra):
# a warning there cannot be fixed without touching the board.
STRICT := -Wall -Wextra -Werror -Wconversion -Wno-sign-conversion
BOARD := -Wall -Wextra --coverage

MAIN_OBJS := $(MAIN_SIM:%=$(BUILD)/main/%.o)
CORE_OBJS := $(patsubst $(COMP)/%.c,$(BUILD)/cores/%.o,$(CORES))
SIM_OBJS := $(SIM:%.c=$(BUILD)/sim/%.o)
HEADERS := $(wildcard idf/*.h idf/*/*.h *.h $(MAIN)/*.h $(COMP)/*/include/*.h)

.PHONY: all test coverage clean
all: $(BUILD)/test_kernel $(BUILD)/sim_trip

$(BUILD)/main/%.o: $(MAIN)/%.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(BOARD) -c $< -o $@

$(BUILD)/cores/%.o: $(COMP)/%.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(STRICT) -c $< -o $@

$(BUILD)/sim/%.o: %.c $(HEADERS)
	@mkdir -p $(dir $@)
	$(CC) $(BASE) $(STRICT) -c $< -o $@

$(BUILD)/sim_trip: $(MAIN_OBJS) $(CORE_OBJS) $(SIM_OBJS) $(BUILD)/sim/sim_trip.o
	$(CC) $(SANITIZE) --coverage $^ -o $@ -lpthread -lcrypto

$(BUILD)/test_kernel: $(BUILD)/sim/sim_kernel.o $(BUILD)/sim/test_kernel.o
	$(CC) $(SANITIZE) $^ -o $@ -lpthread

test: $(BUILD)/test_kernel
	$(BUILD)/test_kernel

coverage:
	$(PY) $(FW)/tools/sim_coverage.py $(BUILD)/main $(MAIN)

clean:
	rm -rf $(BUILD)
