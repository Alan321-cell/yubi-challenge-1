.PHONY: help setup run test lint bench ui clean

UV := $(shell command -v uv >/dev/null 2>&1 && echo uv || echo python -m uv)

help:
	@echo "Targets:"
	@echo "  make setup  - Install Python 3.12 and sync locked dev dependencies"
	@echo "  make run    - Build/sync locked environment and run end-to-end pricing pipeline"
	@echo "  make test   - Sync dev dependencies and run pytest with coverage"
	@echo "  make lint   - Run ruff check and strict mypy type checks"
	@echo "  make bench  - Run throughput and worker-scaling benchmark suite"
	@echo "  make ui     - Launch optional Streamlit demo app"
	@echo "  make clean  - Remove build, cache, and generated output artifacts"

setup:
	$(UV) python install 3.12
	$(UV) sync --locked --extra dev

run:
	$(UV) python install 3.12
	$(UV) sync --locked
	$(UV) run --locked --no-sync python -m bondengine --bonds data/sample_bonds.json --curve data/sample_curve.json --orderbook data/sample_orderbook.json --calendars-dir data --output outputs/results.json

test:
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync pytest --cov=bondengine --cov-report=term-missing

lint:
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync ruff check src tests benchmarks tools
	$(UV) run --locked --no-sync mypy src

bench:
	$(UV) sync --locked --extra dev
	$(UV) run --locked --no-sync python -m benchmarks.bench

ui:
	$(UV) sync --locked --extra ui
	$(UV) run --locked --no-sync streamlit run src/bondengine/ui_app.py

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .hypothesis htmlcov .coverage outputs dist build *.egg-info
