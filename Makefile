.PHONY: help setup sync sync-3y stats run run-offline test clean

PYTHON := .venv/bin/python
CLI := .venv/bin/octopus-analysis
PYTEST := .venv/bin/pytest

help:
	@echo "Octopus Energy Agile Analysis - Available targets:"
	@echo "  make setup        Create .venv and install dependencies"
	@echo "  make sync         Incrementally sync missing rates for default tariff (AGILE-24-10-01)"
	@echo "  make sync-3y      Incrementally sync full 3+ year Agile history (AGILE-23-12-06)"
	@echo "  make stats        Print summary analytics from local SQLite cache"
	@echo "  make run          Incrementally sync and launch interactive web dashboard"
	@echo "  make run-offline  Launch dashboard strictly from local SQLite cache (no API calls)"
	@echo "  make test         Run pytest test suite"
	@echo "  make clean        Remove caches and build artifacts (preserves .env and data/)"

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt
	.venv/bin/pip install --no-deps -e .

sync:
	$(CLI) sync --years 3

sync-3y:
	$(CLI) sync --product AGILE-23-12-06 --years 3

stats:
	$(CLI) stats

run:
	$(CLI) serve

run-offline:
	$(CLI) serve --no-sync

test:
	$(PYTEST) -v

clean:
	rm -rf __pycache__ .pytest_cache build dist src/*.egg-info src/octopus_analysis/__pycache__ tests/__pycache__
