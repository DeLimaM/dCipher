# Host tests of the slcan core (gcc + gcov), without ESP-IDF.
# Objects go outside Nextcloud.
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-host-tests
SRC := ../../components/slcan/slcan.c
WL := ../../components/slcan/include/slcan_whitelist.h
TRIP := ../../components/tripcore/tripcore.c
NET := ../../components/tripcore/tripnet.c
SLEEP := ../../components/tripcore/tripsleep.c
ARCHIVE := ../../components/tripcore/tcarchive.c
CONF := ../../components/tripcore/tripconf.c
OTA := ../../components/tripcore/tripota.c
CFLAGS := -std=c11 -Wall -Wextra -Werror -Wconversion -Wno-sign-conversion -O0 -g --coverage \
          -fsanitize=address,undefined -I$(abspath ../../components/slcan/include) \
          -I$(abspath ../../components/tripcore/include) -I$(abspath .)

.PHONY: test clean
test: $(BUILD)/test_slcan $(BUILD)/test_tripcore $(BUILD)/test_tcarchive $(BUILD)/test_tripconf $(BUILD)/test_tripota
	cd $(BUILD) && ./test_slcan
	cd $(BUILD) && gcov -b test_slcan-slcan.gcda | grep -A4 "File .*slcan.c'"
	cd $(BUILD) && ./test_tripcore
	cd $(BUILD) && gcov -b test_tripcore-tripcore.gcda | grep -A4 "File .*tripcore.c'"
	cd $(BUILD) && gcov -b test_tripcore-tripnet.gcda | grep -A4 "File .*tripnet.c'"
	cd $(BUILD) && gcov -b test_tripcore-tripsleep.gcda | grep -A4 "File .*tripsleep.c'"
	cd $(BUILD) && ./test_tcarchive
	cd $(BUILD) && gcov -b test_tcarchive-tcarchive.gcda | grep -A4 "File .*tcarchive.c'"
	cd $(BUILD) && ./test_tripconf
	cd $(BUILD) && gcov -b test_tripconf-tripconf.gcda | grep -A4 "File .*tripconf.c'"
	cd $(BUILD) && ./test_tripota
	cd $(BUILD) && gcov -b test_tripota-tripota.gcda | grep -A4 "File .*tripota.c'"

$(BUILD)/test_tripota: test_tripota.c $(OTA) ../../components/tripcore/include/tripota.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripota-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(OTA)) $(abspath test_tripota.c) -o test_tripota

$(BUILD)/test_tripconf: test_tripconf.c $(CONF) ../../components/tripcore/include/tripconf.h \
                        ../../components/tripcore/include/tripnet.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripconf-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(CONF)) $(abspath test_tripconf.c) -o test_tripconf

$(BUILD)/test_tcarchive: test_tcarchive.c $(ARCHIVE) ../../components/tripcore/include/tcarchive.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tcarchive-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(ARCHIVE)) $(abspath test_tcarchive.c) -o test_tcarchive

$(BUILD)/test_tripcore: test_tripcore.c $(TRIP) $(NET) $(SLEEP) $(SRC) ../../components/tripcore/include/tripcore.h \
                        ../../components/tripcore/include/tripsleep.h \
                        ../../components/tripcore/include/tripnet.h \
                        ../../components/tripcore/include/poll_table.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_tripcore-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(TRIP)) $(abspath $(NET)) $(abspath $(SLEEP)) $(abspath $(SRC)) $(abspath test_tripcore.c) -o test_tripcore

$(BUILD)/test_slcan: test_slcan.c whitelist_corpus.h $(SRC) $(WL) ../../components/slcan/include/slcan.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_slcan-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(SRC)) $(abspath test_slcan.c) -o test_slcan

clean:
	rm -rf $(BUILD)
