# make seed | make dev | make test | make test-pg   (Windows without make: use scripts\*.ps1)
PY ?= backend/.venv/bin/python
ifeq ($(OS),Windows_NT)
PY = backend/.venv/Scripts/python
endif

setup:
	python -m venv backend/.venv && $(PY) -m pip install -r backend/requirements.txt && cd frontend && npm install

seed:
	cd backend && ../$(PY) scripts/seed.py

dev:
	cd backend && ../$(PY) -m uvicorn app.main:app --port 8000 --reload & cd frontend && npm run dev

test:
	cd backend && ../$(PY) -m pytest -q

# Same suite on Postgres: make test-pg PG_URL=postgresql+psycopg://user@localhost:5432/upay_test  (the database must exist)
PG_URL ?= postgresql+psycopg://postgres@localhost:5432/upay_test
test-pg:
	cd backend && UPAY_TEST_DB_URL=$(PG_URL) ../$(PY) -m pytest -q
