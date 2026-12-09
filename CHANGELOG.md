# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `status --timeout` sets the Docker command timeout (default 5 seconds,
  maximum 120) so slow Docker daemons do not fail the read-only snapshot.

### Tests

- Cover legacy newline-delimited `docker compose ps --format json` output when
  `status` parses container state.
- Cover `status --timeout` forwarding and validation of out-of-range values.

## [0.1.0] - 2026-11-28

### Added

- `private-ai-kit` CLI with `profiles`, `validate`, `render`, `deploy`, `health`,
  `status`, `upgrade`, `backup`, `rollback`, `demo`, and `version`.
- Strict `pai/v1` `DeploymentConfig` schema with unknown-key rejection,
  environment interpolation, secret-name rules, and profile compatibility checks.
- Profiles: `minimal`, `single-server-production`, `multi-model`, `private-api`,
  and `monitored`. `multi-node` is documented roadmap only and rejected by the CLI.
- Deterministic Jinja2 rendering of Compose, gateway config, Prometheus/Alert
  rules, Grafana provisioning, Caddyfile, Ansible inventory/playbook/roles,
  `.env.example`, README, and a hashed `manifest.json`.
- Generated `gateway/config.yaml` matches repository 03's `GatewayConfig` schema:
  `server`, local keys-file auth, and `auth.mode: security-service` with
  `auth.security_service_url` for the `private-api` profile. The security service
  port is standardized to `8443`.
- Metering-enabled profiles require `METERING_API_KEY` and inject it into the
  gateway as a secret reference; the generated gateway config uses
  `metering.api_key: ${METERING_API_KEY}`.
- The security service port is aligned with repository 11 at `8443`, and the
  installation guide documents building the collection images locally when the
  `ghcr.io/oasabdul/...:0.1.0` tags are not published.
- Metering and security migrations run as one-shot Compose services before the
  applications. Security uses a separate `pai_security` database created by the
  rendered PostgreSQL init script; the migration uses `--no-bootstrap` so it
  never writes an admin key to logs.
- Secrets-by-reference only: Compose `${VAR}` references, read-only keys mounts,
  empty env-example values, no secret defaults.
- Compose v2 services with health checks, `depends_on` health conditions, restart
  policies, log rotation, GPU reservations, named volumes, and non-privileged
  containers.
- Idempotent Ansible roles: `common`, `docker`, `nvidia`, `inference`,
  `monitoring`, and opt-in `security`; generated self-contained playbook.
- Health checks for gateway, runtimes, metering, security, Prometheus, Grafana,
  PostgreSQL, Redis, and optional TLS certificate expiry, with JSON output and
  exit code 2 for degradation.
- Read-only `status` command reporting the configured profile, recorded release
  and bundle verification, expected services, Compose container state when Docker
  is available, and a concise container-health summary, with deterministic JSON
  output. It never starts, stops, pulls, or writes anything.
- Backup of PostgreSQL dumps, config/rendered files, named-volume metadata, and
  SHA-256 checksums; secret files and model files excluded.
- Upgrade with pre-upgrade backup, image pull, `up -d --wait`, health checks,
  automatic rollback of the previous release, and explicit `rollback`.
- Offline demo for `minimal`, `single-server-production`, and `monitored`;
  `docker compose config` validation when available.
- Unit tests with local mock HTTP servers and a fake command runner; no GPU,
  Docker daemon, or Ansible required by default.
- Docs for installation, configuration, architecture, profiles, single-server,
  existing GPU servers, single/multi-GPU, multi-model, operations,
  upgrade/rollback, backup/recovery, secrets, security, integration,
  troubleshooting, development, testing, and the multi-node roadmap.
- CI for Python 3.11/3.12/3.13, Ruff, mypy, unit tests, demo, Ansible syntax check,
  and package build.

### Known limitations

- Single Docker host only; no Kubernetes, Helm, or multi-node orchestration.
- No external PostgreSQL/Redis mode, image scanning, SBOM, or secrets-manager
  integration.
- Grafana dashboards are not duplicated; repository 04 artifacts must be copied.
- Exact env schemas for metering/security images and the gateway security block
  must be verified against the owning repositories.
- DCGM exporter requires `SYS_ADMIN` and may need additional NVIDIA configuration.
- Live Docker/Ansible deployment is not exercised in the default test suite or by
  the demo.