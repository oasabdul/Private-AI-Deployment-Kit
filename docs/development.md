# Development

## Setup

```bash
uv venv
uv pip install -e '.[dev]'
uv run ruff check .
uv run mypy
uv run pytest -m "not integration and not gpu" -q
```

The dev environment is Python 3.11+ (CI covers 3.11–3.13). No GPU, Docker daemon,
or Ansible is needed for unit tests.

## Repository layout

```text
src/private_ai_deployment_kit/
  cli.py             Typer commands and exit-code mapping
  config.py          YAML load, interpolation, schema validation
  schemas.py         Pydantic models and default images
  profiles.py        Static profile metadata and policies
  validation.py      Profile/GPU/port/secret rules, config hashing
  stack.py           Resolved models and service plan
  compose.py         Compose document builder
  observability.py   Gateway/Prometheus/Alertmanager config builders
  renderer.py        Jinja2 rendering, manifest, safe writes
  deploy.py          Ansible orchestration
  health.py          HTTP/Docker/TLS checks
  backup.py          PostgreSQL dump/files/volumes/checksums
  upgrade.py         Upgrade/rollback orchestration
  state.py           Release pointers and releases
  runner.py          Shell-free subprocess abstraction
  secrets.py         Env-example names only
  templates/         Jinja2 templates (packaged)
deploy/ansible/      Roles and playbooks (packaged for rendering)
tests/unit/          Default suite
tests/integration/   Real Docker/Ansible (marker integration)
tests/gpu/           Real GPU (marker gpu)
docs/                Documentation
examples/            Valid configs for every profile
```

## Adding or changing a profile

1. Update `Profiles` metadata in `profiles.py` (hardware, policies, services).
2. Update compatibility logic in `validation.py`.
3. Update service toggles in `stack.py` and Compose builders if needed.
4. Update templates and rendered README.
5. Add an example under `examples/` and docs under `docs/profiles.md`.
6. Add render/config tests for expected services and invalid combinations.
7. Bump the minor version and changelog if the profile set changes.

Do not add `multi-node` implementation without the roadmap prerequisites. The CLI
must keep rejecting it until real multi-host support exists.

## Templates

Templates are under `src/private_ai_deployment_kit/templates/` and use strict
undefined variables. YAML is built as Python dictionaries and dumped with the
`toyaml` filter to avoid indentation bugs. Every rendered YAML file must parse
and `docker compose config` must pass for every profile.

Rendering must be deterministic. Use sorted data, avoid sets in output, and never
embed the current time except through `_generated_at()` / `SOURCE_DATE_EPOCH`.
No secret values may enter template context.

## Ansible changes

- Prefer builtin modules over `shell`/`raw`; the test suite fails on both.
- Every `command` needs `changed_when`, `creates`, or `removes`.
- Add handlers for restarts; notify only on actual changes.
- Never install NVIDIA drivers silently.
- Never add passwords, keys, or tokens to defaults or tasks.
- Add `when` guards for optional roles and safe defaults for security.
- Update `tests/unit/test_ansible.py` expectations if adding a role/module.

Run the syntax check with Ansible installed:

```bash
cd deploy/ansible
ansible-playbook -i localhost, -c local playbooks/site.yml --syntax-check
```

CI also runs this. Unit tests do not execute Ansible.

## Compose rules

- No privileged containers unless a documented NVIDIA requirement; prefer
  specific capabilities (DCGM uses `SYS_ADMIN`).
- Health checks for business services; `depends_on` health conditions.
- Restart policy `unless-stopped`, JSON-file log rotation.
- Internal ports bind to `127.0.0.1`; only gateway/Caddy are public.
- No secrets as literal env values, only `${VAR}` references.
- Named volumes for persistent state; model paths read-only bind mounts.
- Do not add Kubernetes/Helm artifacts.

## Error handling

Use the typed errors in `errors.py`:

- `ConfigError` exit 3;
- `UnsupportedError` exit 4;
- `OperationError` exit 1;
- health exit 2 is produced by `HealthReport.exit_code`.

CLI commands use the guard context manager, which emits JSON errors when `--json`
is set and human errors to stderr otherwise. Do not print secret values in errors
or logs.

## Code quality

```bash
uv run ruff check .
uv run ruff format --check .   # optional; formatting is not enforced
uv run mypy
```

Ruff selects `E,F,I,UP,B,SIM,RUF` at line length 100. Mypy checks the package with
lenient third-party imports (`typer`, `yaml` stubs are installed).

## Adding an operation

- Add a manager class with an injectable `CommandRunner` and a dry-run path.
- Never call `subprocess` directly; use `runner.py`.
- Never run `docker compose down` or pass `--volumes`.
- Add tests with a fake runner, including failure and rollback paths.
- Update CLI, docs, changelog, and rendered README if operator-facing.

## Packaging

`hatchling` builds the wheel. The Ansible roles are force-included as package
data, and templates are inside the package. Test a wheel install before release:

```bash
uv build
python -m venv /tmp/pai-wheel
/tmp/pai-wheel/bin/pip install dist/*.whl
/tmp/pai-wheel/bin/private-ai-kit demo --output /tmp/pai-wheel-demo
```

## Release checklist

- [ ] Version bumped in `pyproject.toml`, `__init__.py`, `VERSION`.
- [ ] CHANGELOG entry added.
- [ ] `ruff`, `mypy`, unit tests, demo pass.
- [ ] `docker compose config` passes for all examples.
- [ ] `ansible-playbook --syntax-check` passes (requires Ansible).
- [ ] Wheel/sdist build and install test.
- [ ] Docs updated; limitations honest.
- [ ] Tag `vX.Y.Z`; do not publish from a dirty tree.