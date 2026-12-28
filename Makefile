# Shortcuts. On Windows run the commands inside directly, or use WSL / Git Bash.
.PHONY: venv install lint fmt test up setup run sample docker-build

venv:            ## create the virtual environment (then activate it yourself)
	python -m venv venv

install:         ## install runtime + dev dependencies
	pip install -r requirements-dev.txt

lint:            ## what CI checks
	ruff check . && ruff format --check .

fmt:             ## fix style automatically
	ruff check --fix . && ruff format .

test:            ## all tests (end-to-end ones need ClickHouse + the read-only user)
	pytest

up:              ## start ClickHouse in Docker
	docker compose up -d clickhouse

setup:           ## one-time: read-only user, knowledge base, health check
	python create_readonly_user.py && python ingest.py && python check_setup.py

run:             ## start the app with auto-reload
	uvicorn api:app --reload --port 8000

sample:          ## load synthetic demo data (same as CI does)
	python etl/sample_data.py sample.xlsx && python etl/load_excel_to_clickhouse.py sample.xlsx --user $${CH_ADMIN_USER:-admin} --password $${CH_ADMIN_PASSWORD:-admin}

docker-build:    ## build the production image
	docker build -t furniture-chatbot:local .
