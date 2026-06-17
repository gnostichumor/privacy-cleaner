PY := .venv/bin/python

.PHONY: lint type-check test check build run down import-brokers smoke clean

lint:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .

fmt:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

type-check:
	$(PY) -m mypy app/

test:
	$(PY) -m pytest

check: lint type-check test

build:
	docker compose build

run:
	docker compose up -d

down:
	docker compose down

import-brokers:
	docker compose run --rm app python -m scripts.import_brokers

smoke:
	bash scripts/smoke.sh

shell:
	docker compose run --rm app bash

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -name "*.pyc" -delete
	rm -f state.db
