# Everyday commands. `make check` must pass before any deployment (deploy/nas/deploy.sh runs it).
PY := .venv/bin/python
RUFF := .venv/bin/ruff

.PHONY: check check-fast check-medianav lint test test-firmware test-js deploy deploy-rollback flash

check: lint test test-firmware test-js

# Short loop while coding: no coverage, stops at the first failure.
check-fast: lint
	$(PY) -m pytest -q --no-cov -x

lint:
	$(RUFF) check src tests bench firmware/tools
	$(RUFF) format --check src tests bench firmware/tools
	.venv/bin/vulture
	$(PY) -m mypy

test:
	$(PY) -m pytest -q

# MediaNav programs, linker and virtual unit (medianav/): outside `check`, the QEMU boots alone take about 30 s.
check-medianav:
	$(RUFF) check medianav
	$(RUFF) format --check medianav
	$(PY) -m pytest -q --no-cov medianav/tests

test-firmware:
	$(MAKE) -s -C firmware/test/host
	$(MAKE) -s -C firmware/test/sim test

test-js:
	if [ -d tests/js ]; then node --test tests/js/; fi

deploy:
	deploy/nas/deploy.sh

deploy-rollback:
	deploy/nas/deploy.sh --rollback

# WiCAN Pro over USB: PORT=/dev/ttyACM0 by default.
flash:
	firmware/flash.sh
