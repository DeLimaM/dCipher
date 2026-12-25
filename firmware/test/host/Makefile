# Host tests of the slcan, tripcore, livecore and buslink cores (gcc + gcov), without ESP-IDF.
# Objects go outside Nextcloud.
# One build directory per copy of the repository (the deployment's copy included): make only compares dates, and would
# otherwise run binaries built from another copy's sources.
TREE := $(shell printf '%s' '$(abspath ../../..)' | sha256sum | cut -c1-12)
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-host-tests/$(TREE)
SRC := ../../components/slcan/slcan.c
WL := ../../components/slcan/include/slcan_whitelist.h
TRIP := ../../components/tripcore/tripcore.c
NET := ../../components/tripcore/tripnet.c
SLEEP := ../../components/tripcore/tripsleep.c
STATE := ../../components/tripcore/tripstate.c
USB := ../../components/tripcore/tripusb.c
ARCHIVE := ../../components/tripcore/tcarchive.c
CONF := ../../components/tripcore/tripconf.c
OTA := ../../components/tripcore/tripota.c
HEAP := ../../components/tripcore/tripheap.c
CPU := ../../components/tripcore/tripcpu.c
WAKE := ../../components/tripcore/tripwake.c
STOPSTART := ../../components/stopstart/stopstart.c
LIVE := ../../components/livecore/livecore.c
LINK := ../../components/buslink/buslink.c
KEY := ../../../medianav/key/core
CFLAGS := -std=c11 -Wall -Wextra -Werror -Wconversion -Wno-sign-conversion -O0 -g --coverage -ffp-contract=off \
          -fsanitize=address,undefined -fno-sanitize-recover=all -I$(abspath ../../components/slcan/include) \
          -I$(abspath ../../components/tripcore/include) -I$(abspath ../../components/stopstart/include) \
          -I$(abspath ../../components/livecore/include) -I$(abspath ../../components/buslink/include) -I$(abspath .) \
          -I$(abspath $(KEY))

# gcov report of one source; the target fails if a line of it was never executed.
define cover
	cd $(BUILD) && gcov -b $(1) | grep -A4 "File .*/$(2)'" > $(2).cov; cat $(BUILD)/$(2).cov; \
	grep -q "Lines executed:100.00%" $(BUILD)/$(2).cov || { echo "$(2): lines never executed by the host tests" >&2; exit 1; }
endef

.PHONY: test clean build-dir
test: $(BUILD)/test_slcan $(BUILD)/test_tripcore $(BUILD)/test_tcarchive $(BUILD)/test_tripconf $(BUILD)/test_tripota \
      $(BUILD)/test_tripheap $(BUILD)/test_tripcpu $(BUILD)/test_tripwake $(BUILD)/test_livecore $(BUILD)/test_buslink $(BUILD)/test_keylive $(BUILD)/test_stopstart
	cd $(BUILD) && ./test_slcan
	$(call cover,test_slcan-slcan.gcda,slcan.c)
	cd $(BUILD) && ./test_tripcore
	$(call cover,test_tripcore-tripcore.gcda,tripcore.c)
	$(call cover,test_tripcore-tripnet.gcda,tripnet.c)
	$(call cover,test_tripcore-tripsleep.gcda,tripsleep.c)
	$(call cover,test_tripcore-tripstate.gcda,tripstate.c)
	$(call cover,test_tripcore-tripusb.gcda,tripusb.c)
	cd $(BUILD) && ./test_tcarchive
	$(call cover,test_tcarchive-tcarchive.gcda,tcarchive.c)
	cd $(BUILD) && ./test_tripconf
	$(call cover,test_tripconf-tripconf.gcda,tripconf.c)
	cd $(BUILD) && ./test_tripota
	$(call cover,test_tripota-tripota.gcda,tripota.c)
	cd $(BUILD) && ./test_tripheap
	$(call cover,test_tripheap-tripheap.gcda,tripheap.c)
	cd $(BUILD) && ./test_tripcpu
	$(call cover,test_tripcpu-tripcpu.gcda,tripcpu.c)
	cd $(BUILD) && ./test_tripwake
	$(call cover,test_tripwake-tripwake.gcda,tripwake.c)
	cd $(BUILD) && ./test_livecore
	$(call cover,test_livecore-livecore.gcda,livecore.c)
	cd $(BUILD) && ./test_buslink
	$(call cover,test_buslink-buslink.gcda,buslink.c)
	cd $(BUILD) && ./test_keylive
	$(call cover,test_keylive-keylive.gcda,keylive.c)
	cd $(BUILD) && ./test_stopstart
	$(call cover,test_stopstart-stopstart.gcda,stopstart.c)

$(BUILD)/test_stopstart: test_stopstart.c $(STOPSTART) $(SRC) ../../components/stopstart/include/stopstart.h \
                         ../../components/tripcore/include/tripcore.h ../../components/slcan/include/slcan.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_stopstart-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(STOPSTART)) $(abspath $(SRC)) $(abspath test_stopstart.c) -o test_stopstart

$(BUILD)/test_keylive: test_keylive.c $(KEY)/keylive.c $(KEY)/keylive.h $(KEY)/format_cases.h $(KEY)/record.c $(LIVE) \
                       $(LINK) ../../components/livecore/include/live_table.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_keylive-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(KEY)/keylive.c) $(abspath $(KEY)/record.c) $(abspath $(LIVE)) \
	    $(abspath $(LINK)) $(abspath test_keylive.c) -o test_keylive -lm

$(BUILD)/test_buslink: test_buslink.c $(LINK) ../../components/buslink/include/buslink.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_buslink-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(LINK)) $(abspath test_buslink.c) -o test_buslink

$(BUILD)/test_tripota: test_tripota.c $(OTA) ../../components/tripcore/include/tripota.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripota-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(OTA)) $(abspath test_tripota.c) -o test_tripota

$(BUILD)/test_tripheap: test_tripheap.c $(HEAP) ../../components/tripcore/include/tripheap.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripheap-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(HEAP)) $(abspath test_tripheap.c) -o test_tripheap

$(BUILD)/test_tripcpu: test_tripcpu.c $(CPU) ../../components/tripcore/include/tripcpu.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripcpu-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(CPU)) $(abspath test_tripcpu.c) -o test_tripcpu

$(BUILD)/test_tripwake: test_tripwake.c $(WAKE) ../../components/tripcore/include/tripwake.h \
                        ../../components/tripcore/include/tripsleep.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripwake-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(WAKE)) $(abspath test_tripwake.c) -o test_tripwake

$(BUILD)/test_livecore: test_livecore.c $(LIVE) ../../components/livecore/include/livecore.h \
                         ../../components/livecore/include/live_table.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_livecore-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(LIVE)) $(abspath test_livecore.c) -o test_livecore -lm

$(BUILD)/test_tripconf: test_tripconf.c $(CONF) ../../components/tripcore/include/tripconf.h \
                        ../../components/tripcore/include/tripnet.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripconf-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(CONF)) $(abspath test_tripconf.c) -o test_tripconf

$(BUILD)/test_tcarchive: test_tcarchive.c $(ARCHIVE) ../../components/tripcore/include/tcarchive.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tcarchive-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(ARCHIVE)) $(abspath test_tcarchive.c) -o test_tcarchive

$(BUILD)/test_tripcore: test_tripcore.c $(TRIP) $(NET) $(SLEEP) $(STATE) $(USB) $(SRC) ../../components/tripcore/include/tripcore.h \
                        ../../components/tripcore/include/tripsleep.h \
                        ../../components/tripcore/include/tripnet.h \
                        ../../components/tripcore/include/tripusb.h \
                        ../../components/tripcore/include/poll_table.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripcore-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(TRIP)) $(abspath $(NET)) $(abspath $(SLEEP)) $(abspath $(STATE)) $(abspath $(USB)) $(abspath $(SRC)) $(abspath test_tripcore.c) -o test_tripcore

$(BUILD)/test_slcan: test_slcan.c whitelist_corpus.h $(SRC) $(WL) ../../components/slcan/include/slcan.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_slcan-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(SRC)) $(abspath test_slcan.c) -o test_slcan

clean:
	rm -rf $(BUILD)

build-dir:
	@echo $(BUILD)
