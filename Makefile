VENV := .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
UDOM := $(VENV)/bin/udom

.PHONY: setup update local-ai bench-local play test test-changed push lint fmt sim spike-agy review-ui

setup:
	test -d $(VENV) || python3 -m venv $(VENV)
	$(PIP) install -e ".[dev]"
	@if [ "$$UDOM_SKIP_LOCAL_AI" != "1" ]; then $(PY) tools/install_local_ai.py --best-effort; fi

update:
	git pull --ff-only
	$(MAKE) setup

local-ai:
	$(PY) tools/install_local_ai.py

bench-local:
	$(PY) tools/bench_local_ai.py

play:
	$(UDOM)

test:
	$(VENV)/bin/pytest

test-changed:
	$(PY) tools/changed_tests.py

push:
	$(PY) tools/dev.py push

lint:
	$(VENV)/bin/ruff check src tests tools

fmt:
	$(VENV)/bin/ruff format src tests tools
	$(VENV)/bin/ruff check --fix src tests tools

sim:
	$(UDOM) --sim

spike-agy:
	$(PY) tools/spike_agy.py

review-ui:
	$(PY) tools/review_ui.py
