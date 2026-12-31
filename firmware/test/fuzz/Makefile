# Damaged inputs, drawn by libFuzzer under the memory checks of clang. The draw is the same at every run: a failure is
# played again by the same command. Longer, with other draws: make RUNS=50000000 SEED=0
CLANG ?= clang-20
RUNS ?= 1000000
SEED ?= 1
TREE := $(shell printf '%s' '$(abspath ../../..)' | sha256sum | cut -c1-12)
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-fuzz/$(TREE)
COMPONENTS := ../../components
FLAGS := -std=gnu17 -O1 -g -Wall -Wextra -Werror -fsanitize=fuzzer,address,undefined -fno-sanitize-recover=all \
         -I$(COMPONENTS)/tripcore/include -I$(COMPONENTS)/livecore/include -I$(COMPONENTS)/slcan/include
SOURCES := $(wildcard $(COMPONENTS)/tripcore/*.c) $(COMPONENTS)/livecore/livecore.c $(COMPONENTS)/slcan/slcan.c
TARGETS := fuzz_text fuzz_live fuzz_archive

.PHONY: all $(TARGETS)

# Each input plays a whole life of the card.
fuzz_archive: RUNS := $(shell expr $(RUNS) / 20)

all: $(TARGETS)

$(TARGETS): %: $(BUILD)/%
	mkdir -p $(BUILD)/found
	$(BUILD)/$@ -runs=$(RUNS) -seed=$(SEED) -max_len=2048 -verbosity=0 -artifact_prefix=$(BUILD)/found/$@- 2>$(BUILD)/$@.log \
	    || { tail -40 $(BUILD)/$@.log; exit 1; }
	@echo "$@: $(RUNS) damaged inputs, no fault"

$(BUILD)/%: %.c $(SOURCES) $(wildcard $(COMPONENTS)/*/include/*.h)
	mkdir -p $(BUILD)
	$(CLANG) $(FLAGS) $< $(SOURCES) -o $@ -lm
