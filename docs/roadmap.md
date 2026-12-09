# Roadmap

This roadmap lists honest, near-term work for the 0.1.x line. It is not a
release promise: items move only when they can be implemented with tests, docs,
and the safety rules in [CONTRIBUTING.md](../CONTRIBUTING.md). Anything that
requires a second active host belongs to a separate orchestration effort, not
this kit.

## Guiding constraints

- One Docker host per deployment; single-server is a feature, not a temporary
  limitation to hide.
- No Kubernetes, Helm, or scheduler integration in 0.1.x.
- No silent NVIDIA driver installation or upgrade.
- No destructive restore, volume deletion, or plaintext secret generation.
- Every user-facing option ships with validation, docs, and offline tests.

## Planned next

### Verify integration contracts with owning repositories

The gateway, metering, and security images are referenced by tag and their
environment contracts are owned elsewhere. The next step is to pin the exact
variable and endpoint expectations in tests: gateway keys-file schema, metering
database usage, security `--no-bootstrap` migration behaviour, and health
endpoint response bodies. This reduces the risk of a render that validates but
fails only on a live host.

### Render or fetch a minimal Grafana dashboard

Grafana provisioning exists, but dashboards are not bundled because the
collection's observability repository owns them. A small starter dashboard for
gateway request rate, latency, runtime availability, and GPU utilization would
make `monitored` useful without copying artifacts by hand. It must remain
optional and not duplicate the upstream source of truth.

### Safer release and backup retention

Retained releases and backups currently require manual cleanup. A `prune`
command can be useful only if it refuses to delete the current or previous
release, requires an off-host backup confirmation, and never targets named
volumes. This is deliberately lower priority than upgrade correctness.

### Structured output for operational commands

`validate`, `render`, `health`, and `status` support `--json`. `deploy`,
`upgrade`, `rollback`, and `backup` still print human-oriented text. Adding stable
JSON results (without secrets) would make automation and CI wrappers easier, but
requires a documented result schema first.

### Restore assistance without automatic data loss

A restore command should verify checksums, show exactly which database and files
would be replaced, require explicit confirmation, and refuse to run while the
stack is serving traffic. Silent or default restore is out of scope.

## Exploring

- External PostgreSQL/Redis endpoints, with explicit validation and no fallback
  to local containers.
- Image digest pinning helpers and an SBOM/image-scanning workflow that can run in
  CI without requiring a GPU.
- An opt-in rendered-example drift check comparing `scripts/render_examples.py`
  output across two `SOURCE_DATE_EPOCH` values.
- Integration coverage on a self-hosted runner with a real Docker daemon and a
  disposable GPU host.
- A minimal, non-secret example gateway keys fixture documented by the gateway
  repository, used only in tests.
- Python 3.14 support after dependencies and CI images are ready.

## Not planned for 0.1.x

- Multi-node scheduling, clustering, or a control plane across hosts.
- Kubernetes manifests, Helm charts, or operators.
- Automatically installing or upgrading NVIDIA drivers.
- A secrets manager implementation inside the kit; the kit references secrets and
  documents integration instead.
- Automatic PostgreSQL restore during upgrade or rollback.
- Privileged containers or host networking by default.
- Supporting `multi-node` as a deployable profile before the architecture exists.

## How items are chosen

Priority goes to changes that prevent data loss, misleading validation, secret
leaks, or upgrades that fail without a clear recovery path. Performance features
and new profiles come after the existing five profiles are proven on real hosts.
Requests should use the deployment profile issue form and include hardware,
services, validation rules, and constraints.
