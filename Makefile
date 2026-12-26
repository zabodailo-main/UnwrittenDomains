VENV := .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
UDOM := $(VENV)/bin/udom

.PHONY: setup play test lint fmt sim spike-agy spike-sandbox

setup:
	test -d $(VENV) || python3 -m venv $(VENV)
	$(PIP) install -e ".[dev]"

play:
	$(UDOM)

test:
	$(VENV)/bin/pytest

lint:
	$(VENV)/bin/ruff check src tests tools

fmt:
	$(VENV)/bin/ruff format src tests tools
	$(VENV)/bin/ruff check --fix src tests tools

sim:
	$(UDOM) --sim

spike-agy:
	$(PY) tools/spike_agy.py

spike-sandbox:
	$(PY) tools/spike_sandbox.py
