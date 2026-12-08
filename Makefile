.PHONY: up up-infra down down-v ps logs migrate test test-contracts gen-types lint \
	eval-footage eval-footage-smoke eval-harvest calibrate-footage bench-footage

SERVICE ?=
ARGS ?=

up:
	docker compose up -d --build

up-infra:
	docker compose up -d --build postgres rabbitmq minio minio-init

down:
	docker compose down

down-v:
	docker compose down -v

ps:
	docker compose ps

logs:
	docker compose logs -f --tail=100 $(SERVICE)

migrate:
	docker compose exec -T core-api sh -c "cd /app/services/core-api && alembic upgrade head"
	docker compose exec -T agent-service sh -c "cd /app/services/agent-service && alembic upgrade head"
	docker compose exec -T footage-service sh -c "cd /app/services/footage-service && alembic upgrade head"

test:
	uv run pytest packages/contracts/tests
	@for svc in core-api agent-service footage-service media-worker; do \
		if [ -d "services/$$svc/tests" ]; then \
			echo "==> Running tests for services/$$svc"; \
			uv run pytest "services/$$svc/tests"; \
		fi; \
	done
	@if [ -d "tests" ]; then \
		echo "==> Running repo integration/e2e tests"; \
		uv run pytest tests; \
	fi
	@if [ -f "apps/web/package.json" ] && grep -q '"test"' apps/web/package.json; then \
		echo "==> Running tests for apps/web"; \
		npm --prefix apps/web test -- --run; \
	fi

test-contracts:
	uv run pytest packages/contracts/tests

gen-types:
	@if [ -f "apps/web/package.json" ] && grep -q '"gen-types"' apps/web/package.json; then \
		npm --prefix apps/web run gen-types; \
	else \
		mkdir -p apps/web/src/api; \
		npx --yes openapi-typescript http://localhost:$${CORE_API_PORT:-8000}/openapi.json -o apps/web/src/api/schema.d.ts; \
	fi

lint:
	uv run ruff check $(wildcard packages services tests)
	@if [ -f "apps/web/package.json" ]; then \
		npm --prefix apps/web run typecheck; \
	fi

# --- MVP 2: footage search eval / calibration / benchmark -------------------
# Extra flags are passed via ARGS, e.g. `make eval-footage ARGS='--config A5 --split dev'`.

eval-footage:
	uv run python tests/eval/run_eval.py $(ARGS)

eval-footage-smoke:
	uv run python tests/eval/run_eval.py --smoke $(ARGS)

eval-harvest:
	uv run python tests/eval/harvest.py $(ARGS)

calibrate-footage:
	uv run python -m footage_service.scripts.calibrate $(ARGS)

bench-footage:
	uv run python tests/eval/benchmark.py $(ARGS)
