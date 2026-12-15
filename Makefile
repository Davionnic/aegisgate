.PHONY: install dev-backend dev-frontend test lint typecheck seed bench docker-up

install:
	pip install -e ".[dev]"
	cd frontend && npm ci

dev-backend:
	uvicorn aegisgate.main:app --reload --host 0.0.0.0 --port 8000

dev-frontend:
	cd frontend && npm run dev

test:
	pytest backend/tests -v

lint:
	ruff check backend

typecheck:
	mypy backend/aegisgate

seed:
	aegisgate seed

bench:
	aegisgate bench --requests 16 --concurrency 4 --in-process

docker-up:
	docker compose up --build
