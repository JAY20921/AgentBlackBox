# Convenience targets (Unix / Git Bash). Raw commands are listed in CLAUDE.md for PowerShell.
UV ?= uv

.PHONY: install up down db-local db-local-stop migrate api web test test-py test-web lint fmt typecheck check

install:            ## Install Python + web dependencies
	$(UV) sync
	cd web && npm ci

up:                 ## Start the full stack in Docker
	docker compose up --build

down:
	docker compose down

db-local:           ## Embedded Postgres+pgvector without Docker (prints the URL)
	$(UV) run python scripts/local_pg.py

db-local-stop:
	$(UV) run python scripts/local_pg.py --stop

migrate:            ## Apply migrations to ABB_DATABASE_URL
	$(UV) run python -m abb_server.migrations

api:                ## Run the API with auto-reload
	$(UV) run uvicorn abb_server.main:app --reload --port 8000

web:                ## Run the Next.js dev server
	cd web && npm run dev

test: test-py test-web

test-py:
	$(UV) run pytest --cov

test-web:
	cd web && npm test

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	cd web && npm run lint

fmt:
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

typecheck:
	$(UV) run mypy sdk/src server/abb_server server/tests sdk/tests scripts
	cd web && npm run typecheck

check: lint typecheck test   ## Everything CI runs (minus Docker build)
