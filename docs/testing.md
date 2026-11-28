# Testing

## Default suite

```bash
uv run pytest -m "not integration and not gpu" -q
```

Requirements: Python 3.11–3.13. No GPU, Docker daemon, or Ansible. Docker Compose
CLI validation runs when available and skips when not. Tests use local mock HTTP
servers and a fake command runner.

Coverage:

| Area | What is checked |
|---|---|
| Config | valid examples, unknown keys, missing fields, ports, images, paths, GPU/TP bounds, secrets, interpolation, profile compatibility, unsupported profiles |
| Profiles | five supported profiles, roadmap entry, metadata, service expectations, CLI JSON |
| Render | every profile, required files, YAML parse, service sets, health checks, no privileged containers, restart/log rotation, manifest hashes, determinism, stale cleanup, safe writes |
| Secrets | no secret values in any rendered file; empty env-example values |
| Compose | `docker compose config` for all profiles when the CLI is available |
| Ansible | role/task/handler/default/meta presence, YAML parse, modules only, command idempotence annotations, no hardcoded credentials, no Kubernetes manifests, safe security defaults |
| Health | local mock HTTP all-ok, readiness failure, warning body, timeout, connection refused, empty model list, certificate expiry, Docker checks with fake runner, JSON/exit codes |
| Backup | dry run, rendered archive, secret exclusion, DB dump, volume metadata, checksums, failure cleanup, no overwrite |
| Upgrade | dry run writes/executes nothing, successful promotion, pull failure, start failure rollback, health failure rollback, backup failure abort, skip backup, explicit rollback, failure record |
| Deploy | dry run, fake runner success, inventory override, missing inventory/env, failure retains bundle |
| CLI | help, version, validate/render/deploy/backup/upgrade/rollback/demo paths, JSON errors, exit codes |

## Docker Compose validation

The render tests call:

```bash
docker compose --env-file <generated-validation-env> -f compose.yaml config -q
```

This needs the Docker CLI and Compose v2 plugin but **not a running daemon**. The
validation env file contains placeholders and lives outside the rendered bundle;
it is never committed or packaged.

If Docker is unavailable, the test calls `pytest.skip("docker CLI not available")`
or the equivalent. The demo prints a clear skip message instead.

## Ansible validation

The default suite is static:

- parses every role file and playbook with PyYAML;
- asserts roles/tasks/handlers/defaults/meta/READMEs exist;
- rejects `shell`, `raw`, and `script`;
- requires `changed_when`/`creates` for command tasks;
- detects hardcoded credential-like values;
- checks driver-install refusal and security defaults.

The actual syntax check requires Ansible and is not part of the default suite:

```bash
cd deploy/ansible
ANSIBLE_CONFIG=ansible.cfg ansible-playbook -i localhost, -c local \
  playbooks/site.yml --syntax-check
```

CI runs this in a dedicated step. It does not deploy. `docs/development.md`
records it as a release step. Unit tests must not claim it ran if Ansible is
absent.

## Integration tests

```bash
uv run pytest -m integration -q
```

- `test_rendered_compose_with_real_compose_cli` renders and validates Compose.
- `test_ansible_playbooks_syntax_check` runs `--syntax-check` if Ansible exists;
  otherwise skips.

These tests do not pull images, start containers, or deploy. They are excluded
from the default command by marker.

## GPU tests

```bash
uv run pytest -m gpu -q
```

Runs `nvidia-smi` on a real NVIDIA host. Not required for contribution.

## Determinism test

`SOURCE_DATE_EPOCH` is set to a fixed value, two bundles are rendered, and every
file byte plus the manifest hash is compared. The manifest includes
`config_sha256`, file SHA-256/size, image tags, kit version, profile, timestamp,
and a self-hash.

## Secret tests

A sentinel is placed in secret environment variables; every rendered file is
scanned to prove the sentinel never appears. Compose assertions require
`${POSTGRES_PASSWORD}`-style references, and env examples must contain
`NAME=` with no value.

## Writing tests

- Use `tests/support.py` (`FakeRunner`, `MockHTTPServer`) rather than real
  subprocesses or network.
- Use `tmp_path`; never write into the repo during tests.
- Mark real Docker/Ansible tests `@pytest.mark.integration`.
- Mark real GPU tests `@pytest.mark.gpu`.
- Keep tests independent and deterministic; avoid time-dependent assertions.
- Never put real credentials in tests or fixtures.

## CI

The GitHub Actions workflow runs, for Python 3.11/3.12/3.13:

1. install with uv;
2. `ruff check .`;
3. `mypy`;
4. `pytest -m "not integration and not gpu" -q`;
5. `private-ai-kit demo`;
6. `ansible-playbook --syntax-check` (dedicated job with ansible-core);
7. build wheel/sdist.

CI never deploys, pulls images, or contacts a GPU host.