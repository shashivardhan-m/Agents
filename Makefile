.PHONY: help start stop build migrate test lint format clean

help:
	@echo "Agent Reliability Platform - Commands"
	@echo ""
	@echo "Development:"
	@echo "  make start     - Start all services"
	@echo "  make stop      - Stop all services"
	@echo "  make build     - Build Docker images"
	@echo ""
	@echo "Database:"
	@echo "  make migrate   - Run database migrations"
	@echo ""
	@echo "Testing:"
	@echo "  make test      - Run backend tests"
	@echo "  make lint      - Run linters"
	@echo "  make format    - Format code"
	@echo ""
	@echo "Clean:"
	@echo "  make clean     - Clean generated files"

start:
	docker compose up -d --build postgres redis migrate api dispatcher worker beat web

start-backend:
	docker compose up -d --build postgres redis migrate api dispatcher worker beat

start-monitoring:
	docker compose --profile monitoring up -d --build postgres redis migrate api dispatcher worker beat web prometheus grafana

stop:
	docker compose down

build:
	docker compose build api worker web

migrate:
	cd apps/api && alembic upgrade head

test:
	cd apps/api && source .venv/bin/activate && pytest tests/ -v

lint:
	cd apps/api && source .venv/bin/activate && ruff check app/

format:
	cd apps/api && source .venv/bin/activate && ruff format app/

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type d -name "*.egg-info" -exec rm -rf {} +
	rm -f .pytest_cache .coverage
	docker compose down -v