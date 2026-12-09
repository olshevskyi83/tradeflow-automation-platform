PYTHON ?= .venv/bin/python
RUFF ?= .venv/bin/ruff
.PHONY: backend-test backend-unit backend-integration backend-security backend-lint frontend-check compose-check infra-up infra-down migrate bootstrap seed schema-export openapi-export
infra-up:
	docker compose up -d db
infra-down:
	docker compose down
migrate:
	docker compose run --rm backend alembic upgrade head
bootstrap:
	docker compose run --rm -it backend python -m backend.app.management bootstrap --organization-key "$(ORG_KEY)" --organization-name "$(ORG_NAME)" --email "$(ADMIN_EMAIL)"
seed:
	docker compose run --rm -e TRADEFLOW_SEED_ENABLED=true backend python -m backend.app.management seed
backend-test:
	docker compose run --rm -v "$(CURDIR):/app" backend sh -c 'pip install -q "./[dev]" && export TRADEFLOW_DATABASE_URL="$${TRADEFLOW_DATABASE_URL%/*}/tradeflow_test" && python -m pytest backend/tests -q --cov=backend/app --cov-report=term'
backend-unit:
	$(PYTHON) -m pytest backend/tests/test_config.py backend/tests/test_phase2_units.py -q
backend-integration:
	docker compose run --rm -v "$(CURDIR):/app" backend sh -c 'pip install -q "./[dev]" && export TRADEFLOW_DATABASE_URL="$${TRADEFLOW_DATABASE_URL%/*}/tradeflow_test" && python -m pytest backend/tests/test_phase2_database.py backend/tests/test_phase2_api.py backend/tests/test_health.py -q'
backend-security:
	docker compose run --rm -v "$(CURDIR):/app" backend sh -c 'pip install -q "./[dev]" && export TRADEFLOW_DATABASE_URL="$${TRADEFLOW_DATABASE_URL%/*}/tradeflow_test" && python -m pytest backend/tests/test_phase2_api.py -q'
backend-lint:
	$(RUFF) check backend scripts && $(RUFF) format --check backend scripts
frontend-check:
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build
compose-check:
	docker compose config -q
schema-export:
	docker compose run --rm -e TRADEFLOW_SOURCE_COMMIT="$$(git rev-parse HEAD)" -v "$(CURDIR):/app" backend python scripts/export_phase2_schema.py
openapi-export:
	$(PYTHON) scripts/export_phase2_openapi.py
