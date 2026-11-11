# Tests hôte de l'analyse des trames de la sonde NCM (gcc + gcov), sans ESP-IDF. Objets hors de Nextcloud.
BUILD ?= $(HOME)/.cache/voiture-ecu/firmware-host-tests-ncm
SRC := ../main/trames.c
CFLAGS := -std=c11 -Wall -Wextra -Werror -Wconversion -Wno-sign-conversion -O0 -g --coverage \
          -fsanitize=address,undefined -I$(abspath ../main)

.PHONY: test clean
test: $(BUILD)/test_trames
	cd $(BUILD) && ./test_trames
	cd $(BUILD) && gcov -b test_trames-trames.gcda | grep -A4 "File .*trames.c'"

$(BUILD)/test_trames: test_trames.c $(SRC) ../main/trames.h
	mkdir -p $(BUILD)
	rm -f $(BUILD)/test_trames-*.gcda
	cd $(BUILD) && $(CC) $(CFLAGS) $(abspath $(SRC)) $(abspath test_trames.c) -o test_trames

clean:
	rm -rf $(BUILD)
