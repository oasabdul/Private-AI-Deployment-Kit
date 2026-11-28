.DEFAULT_GOAL := help
.PHONY: help install lint test test-integration demo validate render compose-check ansible-check build clean

help:
	@echo "Targets:"
	@echo "  install            Create .venv and install the package with dev extras"
	@echo "  lint               Run ruff and mypy"
	@echo "  test               Run unit tests (no GPU, Docker daemon, or Ansible)"
	@echo "  test-integration   Run integration tests (requires Docker/Ansible)"
	@echo "  demo               Render and validate the demo profiles offline"
	@echo "  validate           Validate all example configurations"
	@echo "  render             Render all examples into build/rendered"
	@echo "  compose-check      Validate rendered Compose files with docker compose config"
	@echo "  ansible-check      Run ansible-playbook --syntax-check (requires ansible-core)"
	@echo "  build              Build wheel and source distribution"
	@echo "  clean              Remove build and cache artifacts"

install:
	uv venv
	uv pip install -e '.[dev]'

lint:
	uv run ruff check .
	uv run mypy

test:
	uv run pytest -m "not integration and not gpu" -q

test-integration:
	uv run pytest -m "integration" -q

demo:
	uv run private-ai-kit demo

validate:
	@for f in examples/*.yaml; do uv run private-ai-kit validate --config "$$f" || exit $$?; done

render:
	uv run python scripts/render_examples.py

compose-check: render
	@for d in build/rendered/*/; do \
		echo "Validating $$d"; \
		docker compose --env-file "$${d}env/.env.example" -f "$${d}compose.yaml" config -q || exit 1; \
	done

ansible-check:
	cd deploy/ansible && ansible-playbook -i localhost, -c local playbooks/site.yml --syntax-check

build:
	uv build

clean:
	rm -rf build dist .pytest_cache .ruff_cache .mypy_cache .coverage htmlcov
	find . -type d -name __pycache__ -prune -exec rm -rf {} +