.PHONY: demo demo-kill data eval reproduce-eval lint typecheck test ci ui verify-bundle claims-check benchmark chaos

# Generates a random local database password on first use; never commits one.
demo:
	@test -n "$$POSTGRES_PASSWORD" || grep -qs '^POSTGRES_PASSWORD=.' .env || \
		echo "POSTGRES_PASSWORD=$$(openssl rand -hex 16)" >> .env
	docker compose up -d --build

demo-kill:
	@echo "Starting a run, killing a worker mid-run, and verifying resume."
	cd backend && uv run python ../scripts/demo_kill.py

chaos:
	cd backend && uv run python ../scripts/chaos_suite.py

data:
	cd backend && uv run python ../scripts/make_data.py

eval:
	cd backend && uv run python ../scripts/make_eval.py

reproduce-eval:
	cd backend && uv run python ../scripts/reproduce_eval.py

verify-bundle:
	cd backend && uv run python ../scripts/verify_bundle.py $(BUNDLE)

claims-check:
	cd backend && uv run python ../scripts/claims_check.py

benchmark:
	cd backend && uv run python ../scripts/benchmark_scalability.py

lint:
	cd backend && uv run ruff check hindsight ../scripts
	cd backend && uv run lint-imports
	cd web && npx eslint . --max-warnings 0

typecheck:
	cd backend && uv run mypy hindsight --strict
	cd web && npx tsc --noEmit

test:
	cd backend && uv run pytest -q

ci: lint typecheck test claims-check
	docker compose build

ui:
	cd web && npm run dev
