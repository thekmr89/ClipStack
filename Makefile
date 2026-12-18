PYTHON ?= python3
VENV_BIN ?= .venv/bin
PYTEST ?= $(if $(wildcard $(VENV_BIN)/pytest),$(VENV_BIN)/pytest,pytest)
RUFF ?= $(if $(wildcard $(VENV_BIN)/ruff),$(VENV_BIN)/ruff,ruff)
BLACK ?= $(if $(VENV_BIN)/black,$(VENV_BIN)/black,black)
VERSION := $(shell dpkg-parsechangelog -S Version 2>/dev/null || echo 0.1.0-1)
PKG_ARCH := all
PKG_NAME := clipstack
BUILD_DIR := build/deb

.PHONY: test lint format check deb clean

test:
	$(PYTEST)

lint:
	$(RUFF) check src tests
	$(BLACK) --check src tests

format:
	$(RUFF) check --fix src tests
	$(BLACK) src tests

check: lint test

deb:
	@if command -v dpkg-buildpackage >/dev/null 2>&1 && dpkg -s debhelper >/dev/null 2>&1; then \
		dpkg-buildpackage -us -uc -b; \
		mkdir -p dist; \
		mv ../$(PKG_NAME)_*.deb ../$(PKG_NAME)_*.buildinfo ../$(PKG_NAME)_*.changes dist/ 2>/dev/null || true; \
	else \
		./scripts/build-deb.sh; \
	fi

clean:
	rm -rf build dist *.egg-info .pytest_cache .ruff_cache
	find . -type d -name __pycache__ -exec rm -rf {} +
