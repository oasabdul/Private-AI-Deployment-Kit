# Contributing

Contributions are welcome. This repository deploys infrastructure, so changes
must be validated for both correctness and safety. Participation in this project
is governed by the [Code of Conduct](CODE_OF_CONDUCT.md); report unacceptable
behavior to the maintainer via GitHub [@oasabdul](https://github.com/oasabdul).

## Development setup

```bash
uv venv
uv pip install -e '.[dev]'
uv run ruff check .
uv run mypy
uv run pytest -m "not integration and not gpu" -q
uv run private-ai-kit demo
```

Python 3.11–3.13 are supported. No GPU, Docker daemon, or Ansible is required for
the default checks.

## Pre-commit hooks

[`.pre-commit-config.yaml`](.pre-commit-config.yaml) runs Ruff lint fixes and
`ruff format` on changed files:

```bash
uvx pre-commit install
uvx pre-commit run --files path/to/changed_file.py
```

The repository is not yet formatted end-to-end with the pinned Ruff version, so
avoid `--all-files` unless the pull request is deliberately a formatting-only
change. Hooks are a convenience; CI remains the authority and runs the full
`ruff check .`, mypy, and test suite.

## What to change where

- Schema and validation: `schemas.py`, `validation.py`, `config.py`.
- Service composition: `stack.py`, `compose.py`, `observability.py`.
- Rendering and manifest: `renderer.py`, `templates/`.
- Operations: `health.py`, `backup.py`, `upgrade.py`, `deploy.py`, `state.py`.
- Ansible: `deploy/ansible/roles/` and `deploy/ansible/playbooks/`.
- Docs: `docs/`; update `README.md`, `CHANGELOG.md`, and rendered README template
  when operator behaviour changes.
- Examples: add or update a config under `examples/` and tests.

## Non-negotiable rules

- No plaintext secrets, tokens, passwords, or private keys in source, tests,
  examples, generated files, logs, or images.
- No Kubernetes or Helm in 0.1.x.
- No `shell`/`raw` Ansible modules where a builtin module works; every command
  needs `changed_when`, `creates`, or `removes`.
- No privileged Compose containers without a documented NVIDIA requirement.
- Never run `docker compose down --volumes` or delete data in upgrade/rollback.
- Never install or upgrade NVIDIA drivers silently.
- No external services, GPU, or Docker daemon in default tests.
- Profiles must remain honest about what they deploy; `multi-node` stays rejected.
- Every new user-facing option needs docs and tests.
- Keep rendered output deterministic and free of secret values.

## Before opening a pull request

```bash
uv run ruff check .
uv run mypy
uv run pytest -m "not integration and not gpu" -q
uv run private-ai-kit demo

# Requires Docker Compose CLI (no daemon):
for d in build/rendered/*/; do
  docker compose --env-file "$d/env/.env.example" -f "$d/compose.yaml" config -q
done

# Requires Ansible core:
cd deploy/ansible
ANSIBLE_CONFIG=ansible.cfg ansible-playbook -i localhost, -c local \
  playbooks/site.yml --syntax-check
```

If Docker or Ansible is unavailable, say so in the pull request; do not claim a
check passed. CI runs both on Ubuntu.

For security-sensitive changes, read [`SECURITY.md`](SECURITY.md) and
[`docs/security.md`](docs/security.md), and call out the threat-model impact.

## Tests

- Add tests under `tests/unit/` for logic that can run without hardware.
- Use `tests/support.py` fakes and mock HTTP servers.
- Mark real integration tests `@pytest.mark.integration`.
- Mark real GPU tests `@pytest.mark.gpu`.
- Do not weaken tests to make a change pass; fix the implementation or document
  a limitation.

## Code style

- Ruff with `E,F,I,UP,B,SIM,RUF`, line length 100.
- Mypy must pass for the package.
- Prefer small, typed functions and explicit error handling.
- User-facing errors use `ConfigError`, `UnsupportedError`, or `OperationError`
  with actionable details.
- Avoid logging secrets. Use `no_log: true` in Ansible for credential tasks.

## Commits and releases

- Use clear, imperative commit messages.
- Keep changes focused.
- Do not commit generated `.venv`, caches, rendered bundles, env files, or
  backups.
- Version changes follow SemVer; update `VERSION`, `pyproject.toml`,
  `__init__.py`, and `CHANGELOG.md`.
- Release tags are `vX.Y.Z`. This repository does not create a remote or push.

## Reporting issues

Include the kit version, profile, secrets-redacted config, exit code, relevant
logs, and whether Docker/Ansible were involved. Never include prompts,
completions, env files, or keys.

Security issues: follow [`SECURITY.md`](SECURITY.md), not the public issue tracker.