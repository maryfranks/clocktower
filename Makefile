.PHONY: help all check test \
	frontend frontend-lint frontend-typecheck frontend-test frontend-build \
	switchboard switchboard-lint switchboard-format switchboard-format-check switchboard-typecheck switchboard-test \
	chime chime-regulator chime-regulator-lint chime-regulator-format chime-regulator-format-check chime-regulator-typecheck chime-regulator-test \
	escapement escapement-gear escapement-gear-lint escapement-gear-format escapement-gear-format-check escapement-gear-typecheck escapement-gear-test \
	pendulum pendulum-cache pendulum-cache-lint pendulum-cache-format pendulum-cache-format-check pendulum-cache-typecheck pendulum-cache-test

WEB_DIR := app/web
SWITCHBOARD_DIR := services/switchboard-room
CHIME_DIR := services/chime-regulator
ESCAPEMENT_DIR := services/escapement-gear
PENDULUM_DIR := services/pendulum-cache

help:
	@echo "Available targets:"
	@echo "  make all              Run lint, typecheck, and tests for all services"
	@echo "  make frontend         Run lint, typecheck, and tests for app/web"
	@echo "  make switchboard      Run lint, format check, typecheck, and tests for switchboard-room"
	@echo "  make chime-regulator  Run lint, format check, typecheck, and tests for chime-regulator (alias: chime)"
	@echo "  make escapement-gear  Run lint, format check, typecheck, and tests for escapement-gear (alias: escapement)"
	@echo "  make pendulum-cache   Run lint, format check, typecheck, and tests for pendulum-cache (alias: pendulum)"
	@echo ""
	@echo "Granular targets:"
	@echo "  frontend-{lint,typecheck,test,build}"
	@echo "  switchboard-{lint,format,format-check,typecheck,test}"
	@echo "  chime-regulator-{lint,format,format-check,typecheck,test}"
	@echo "  escapement-gear-{lint,format,format-check,typecheck,test}"
	@echo "  pendulum-cache-{lint,format,format-check,typecheck,test}"

all: frontend switchboard chime-regulator escapement-gear pendulum-cache
check: all
test: all

# --- Frontend (app/web) ---
frontend: frontend-lint frontend-typecheck frontend-test

frontend-lint:
	bun run --cwd $(WEB_DIR) lint

frontend-typecheck:
	bun run --cwd $(WEB_DIR) tsc --noEmit

frontend-test:
	bun run --cwd $(WEB_DIR) test

frontend-build:
	bun run --cwd $(WEB_DIR) build

# --- Switchboard Room (services/switchboard-room) ---
switchboard: switchboard-lint switchboard-format-check switchboard-typecheck switchboard-test

switchboard-lint:
	uv run --directory $(SWITCHBOARD_DIR) ruff check .

switchboard-format:
	uv run --directory $(SWITCHBOARD_DIR) ruff format .

switchboard-format-check:
	uv run --directory $(SWITCHBOARD_DIR) ruff format --check .

switchboard-typecheck:
	uv run --directory $(SWITCHBOARD_DIR) mypy src tests

switchboard-test:
	uv run --directory $(SWITCHBOARD_DIR) pytest

# --- Chime Regulator (services/chime-regulator) ---
chime: chime-regulator
chime-regulator: chime-regulator-lint chime-regulator-format-check chime-regulator-typecheck chime-regulator-test

chime-regulator-lint:
	uv run --directory $(CHIME_DIR) ruff check .

chime-regulator-format:
	uv run --directory $(CHIME_DIR) ruff format .

chime-regulator-format-check:
	uv run --directory $(CHIME_DIR) ruff format --check .

chime-regulator-typecheck:
	uv run --directory $(CHIME_DIR) mypy src tests

chime-regulator-test:
	uv run --directory $(CHIME_DIR) pytest

# --- Escapement Gear (services/escapement-gear) ---
escapement: escapement-gear
escapement-gear: escapement-gear-lint escapement-gear-format-check escapement-gear-typecheck escapement-gear-test

escapement-gear-lint:
	uv run --directory $(ESCAPEMENT_DIR) ruff check .

escapement-gear-format:
	uv run --directory $(ESCAPEMENT_DIR) ruff format .

escapement-gear-format-check:
	uv run --directory $(ESCAPEMENT_DIR) ruff format --check .

escapement-gear-typecheck:
	uv run --directory $(ESCAPEMENT_DIR) mypy src tests

escapement-gear-test:
	uv run --directory $(ESCAPEMENT_DIR) pytest

# --- Pendulum Cache (services/pendulum-cache) ---
pendulum: pendulum-cache
pendulum-cache: pendulum-cache-lint pendulum-cache-format-check pendulum-cache-typecheck pendulum-cache-test

pendulum-cache-lint:
	uv run --directory $(PENDULUM_DIR) ruff check .

pendulum-cache-format:
	uv run --directory $(PENDULUM_DIR) ruff format .

pendulum-cache-format-check:
	uv run --directory $(PENDULUM_DIR) ruff format --check .

pendulum-cache-typecheck:
	uv run --directory $(PENDULUM_DIR) mypy src tests

pendulum-cache-test:
	uv run --directory $(PENDULUM_DIR) pytest
