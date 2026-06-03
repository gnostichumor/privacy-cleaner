.PHONY: lint type-check test check build run down import-brokers clean

lint:
	ruff check .
	ruff format --check .

fmt:
	ruff format .
	ruff check --fix .

type-check:
	mypy app/

test:
	pytest

check: lint type-check test

build:
	docker compose build

run:
	docker compose up -d

down:
	docker compose down

import-brokers:
	docker compose run --rm app python scripts/import_brokers.py

shell:
	docker compose run --rm app bash

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -name "*.pyc" -delete
	rm -f state.db
