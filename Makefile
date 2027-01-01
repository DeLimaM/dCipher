# Everyday commands. `make check` must pass before any deployment (deploy/nas/deploy.sh runs it).
PY := .venv/bin/python
RUFF := .venv/bin/ruff
# A process per processor, each taking tests from the others once it has none left.
PARALLEL := -n auto --dist worksteal
SIM_STEPS = $(shell $(MAKE) -s --no-print-directory -C firmware/test/sim build-dir)/steps

.PHONY: check check-fast lint test likeness test-reference test-firmware test-js deploy deploy-rollback flash

check: lint test likeness test-reference test-firmware test-js

# Short loop while coding: no coverage, no real trip, stops at the first failure.
check-fast: lint
	$(PY) -m pytest -q $(PARALLEL) --no-cov -x -m "not reference"

lint:
	$(RUFF) check src tests bench contract firmware/tools
	$(RUFF) format --check src tests bench contract firmware/tools
	.venv/bin/vulture
	$(PY) -m mypy
	node_modules/.bin/eslint
	node_modules/.bin/tsc

test:
	rm -f $(SIM_STEPS)/*.json
	$(PY) -m pytest -q $(PARALLEL) -m "not reference"

# The steps of the board in the car against those of the runs that the tests have just made: none is left out.
likeness: test
	$(PY) firmware/tools/likeness.py hold tests/firmware/car.json $(SIM_STEPS)

# Real trips through the NAS code: without coverage, which makes them four times longer.
test-reference:
	$(PY) -m pytest -q $(PARALLEL) --no-cov -m reference -rs tests/reception/test_reference_trips.py

test-firmware:
	$(MAKE) -s -j$(shell nproc) -C firmware/test/host
	$(MAKE) -s --no-print-directory -C firmware/test/sim test
	$(MAKE) -s --no-print-directory -j3 -C firmware/test/fuzz

test-js:
	if [ -d tests/js ]; then node --test tests/js/; fi

deploy:
	deploy/nas/deploy.sh

deploy-rollback:
	deploy/nas/deploy.sh --rollback

# WiCAN Pro over USB: PORT=/dev/ttyACM0 by default.
flash:
	firmware/flash.sh
