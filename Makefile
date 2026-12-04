.PHONY: help ensure-uv setup run test lint bench ui clean

PYTHON := python3
UV_VERSION := 0.13.12
UV := $(shell command -v uv >/dev/null 2>&1 && echo uv || echo "$(PYTHON) -m uv")

help:
	@echo "Targets:"
	@echo "  make setup  - Bootstrap uv if missing, install Python 3.12, and sync locked dev deps"
	@echo "  make run    - Build/sync locked environment and run end-to-end pricing pipeline"
	@echo "  make test   - Sync dev dependencies and run pytest with coverage"
	@echo "  make lint   - Run ruff check and strict mypy type checks"
	@echo "  make bench  - Run throughput and worker-scaling benchmark suite"
	@echo "  make ui     - Launch optional Streamlit demo app"
	@echo "  make clean  - Remove build, cache, and generated output artifacts"

ensure-uv:
	@command -v uv >/dev/null 2>&1 || $(PYTHON) -m uv --version >/dev/null 2>&1 || PIP_BREAK_SYSTEM_PACKAGES=1 $(PYTHON) -m pip install --user uv==$(UV_VERSION) || PIP_BREAK_SYSTEM_PACKAGES=1 $(PYTHON) -m pip install uv==$(UV_VERSION)

setup: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked --extra dev

run: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked
	$(UV) run --locked --no-sync --module bondengine --bonds data/sample_bonds.json --curve data/sample_curve.json --orderbook data/sample_orderbook.json --calendars-dir data --output outputs/results.json

test: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync pytest --cov=bondengine --cov-report=term-missing

lint: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync ruff check src tests benchmarks tools
	$(UV) run --locked --no-sync mypy src

bench: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync --module benchmarks.bench

ui: ensure-uv
	$(UV) python install 3.12
	$(UV) sync --locked --extra ui
	$(UV) run --locked --no-sync streamlit run src/bondengine/ui_app.py

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis htmlcov .coverage outputs dist build *.egg-info
