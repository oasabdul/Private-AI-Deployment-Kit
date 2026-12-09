# private-ai-deployment-kit

Reproducible, auditable single-server deployment of private NVIDIA AI inference.
The kit renders Docker Compose and Ansible from a validated YAML document, then
supports deploy, health, backup, upgrade, and rollback with one CLI. Kubernetes
is deliberately out of scope for 0.1.0.

`private-ai-kit` is repository 09 in the private AI infrastructure collection. It
is independently adoptable and integrates with the other repositories through
documented HTTP contracts, file paths, and standard Prometheus/OpenAI APIs.

## Overview

Private AI deployments usually fail at the handoff between a demo and an
operable server. This kit makes that handoff explicit:

- one strict configuration schema (`apiVersion: pai/v1`, `kind: DeploymentConfig`);
- five supported profiles with documented hardware envelopes;
- deterministic rendered bundles containing Compose, gateway config, Prometheus
  rules, Grafana provisioning, Ansible inventory/playbook/roles, and a manifest;
- secret references only — rendered files never contain secret values;
- idempotent Ansible roles for host preparation, Docker, NVIDIA toolkit,
  inference, monitoring, and optional hardening;
- health checks with structured JSON and meaningful exit codes;
- backup (PostgreSQL dump + rendered files + volume metadata + checksums) and
  upgrades that roll back containers on failure without deleting volumes.

## Features

- **Strict validation.** Unknown keys, bad ports, duplicate host ports, invalid
  image tags, missing model paths, GPU over-subscription, secret-like defaults,
  profile incompatibility, and unsupported environments are rejected.
- **Five profiles.** `minimal`, `single-server-production`, `multi-model`,
  `private-api`, and `monitored`. `multi-node` is documented as roadmap only and
  the CLI refuses it.
- **Deterministic rendering.** `SOURCE_DATE_EPOCH` produces byte-identical
  bundles; every file is hashed in `manifest.json`, and the manifest has its own
  canonical hash. Re-rendering an owned directory removes only stale generated
  files.
- **Secrets by reference.** Compose uses `${POSTGRES_PASSWORD}`-style references,
  `.env.example` contains names and empty values, and gateway authentication
  points at a read-only keys-file mount. CLI operations consume an env file with
  mode `0600`; they never render secret values.
- **Compose health.** Gateway, runtime, PostgreSQL, Redis, Prometheus, Grafana,
  metering, security, and Alertmanager services declare health checks. Startup
  uses `depends_on` health conditions; logs rotate at 50 MB × 5.
- **Real Ansible.** Six idempotent roles (`common`, `docker`, `nvidia`,
  `inference`, `monitoring`, `security`) use modules, explicit `changed_when`,
  handlers, and no hardcoded credentials. Driver installation is refused.
- **Operations.** Health checks hit gateway/runtime/observability endpoints,
  `pg_isready`, and `redis-cli`. The read-only `status` command summarizes the
  recorded release, expected services, Compose container state, and container
  health without changing anything. Upgrade takes a backup, pulls, starts with
  `--wait`, health-checks, and restores the previous compose release on failure.
- **Offline demo and tests.** The test suite needs no GPU, Docker daemon, or
  Ansible; `docker compose config` is used when the CLI is installed and skipped
  with a clear message otherwise.

## Architecture

```text
DeploymentConfig (pai/v1)
        │  strict Pydantic schema + environment interpolation
        ▼
 Profile compatibility + GPU/port/path/secret validation
        │
        ▼
 Deterministic renderer (Jinja2 + PyYAML)
        │
        ├── compose.yaml ──────────────► docker compose
        ├── gateway/config.yaml ───────► private inference gateway
        ├── prometheus/ + grafana/ ────► observability stack
        ├── env/.env.example ──────────► secret names only
        ├── ansible/ ──────────────────► generated playbook + roles
        └── manifest.json ─────────────► hashes, versions, timestamp
```

Runtime topology per profile: one or more vLLM/SGLang runtimes on the private
`backend` network, a gateway attached to `edge` and `backend`, datastores and
control-plane services on `backend`, and only the gateway (or Caddy on 80/443)
published publicly. Runtime, Prometheus, Grafana, metering, and security ports
bind to `127.0.0.1` for local health checks and SSH tunnels.

See [`docs/architecture.md`](docs/architecture.md) for the full model.

## Profiles and hardware

| Profile | Components | GPU / RAM / disk | TLS |
|---|---|---|---|
| `minimal` | vLLM runtime + gateway | 1 GPU ≥ 24 GB VRAM, 32 GB RAM, 200 GB | external |
| `single-server-production` | runtime + gateway + PostgreSQL + Redis + metering + Prometheus + Grafana | 1–2 GPUs ≥ 48 GB VRAM total, 64 GB RAM, 1 TB NVMe | recommended; optional Caddy |
| `multi-model` | 2–16 vLLM/SGLang runtimes + gateway; optional Prometheus/Grafana | ≥ 2 GPUs, 96 GB RAM, 2 TB | external |
| `private-api` | gateway + security + metering + PostgreSQL + Redis; internal or external runtime | no GPU when external; runtime GPU otherwise | recommended |
| `monitored` | runtime + gateway + Prometheus + Grafana + Alertmanager + node-exporter + DCGM exporter | 1–2 GPUs, 64 GB RAM, 1 TB | external |

Supported GPU families: NVIDIA RTX PRO 6000 Blackwell, H200, B200, DGX/HGX
systems, DGX Spark (arm64), and other CUDA 12.x-capable NVIDIA GPUs. See
[`docs/profiles.md`](docs/profiles.md) for per-profile prerequisites and
[`docs/multi-gpu.md`](docs/multi-gpu.md) for tensor-parallel sizing.

## Quick start

```bash
uv venv
uv pip install -e '.[dev]'
uv run private-ai-kit validate --config examples/minimal.yaml
uv run private-ai-kit render --profile minimal --config examples/minimal.yaml --output ./rendered
uv run private-ai-kit demo
```

Deploying requires a prepared Linux GPU host, Ansible on the controller, and
secret files on the target:

```bash
# On the target: create /etc/pai/pai.env (mode 0600) and the gateway keys file.
private-ai-kit deploy --profile minimal --config examples/minimal.yaml --dry-run
private-ai-kit deploy --profile minimal --config examples/minimal.yaml --yes
private-ai-kit health --config examples/minimal.yaml
```

The profiles reference the collection's gateway, metering, and security images.
If those `ghcr.io/oasabdul/...:0.1.0` tags are not published, build them locally
first using the `docker build` commands in
[`docs/installation.md`](docs/installation.md); Compose will then use the local
tags.

No command in this repository pulls images or changes a host during tests.
`demo` only renders and runs `docker compose config` when available.

## Installation

Requirements:

- Python 3.11–3.13;
- Docker Engine 25+ and Compose v2 for deployment (not needed for rendering or
  the demo);
- Ansible core ≥ 2.15 on the controller for `deploy`;
- Linux target with NVIDIA driver, SSH, sudo, and systemd.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
private-ai-kit version
```

Or with uv:

```bash
uv venv
uv pip install -e '.[dev]'
```

The Python package installs the Ansible roles as package data, so a wheel is
self-contained for rendering. Full instructions are in
[`docs/installation.md`](docs/installation.md).

## Configuration

Configuration is YAML with `apiVersion: pai/v1` and `kind: DeploymentConfig`.
Start from [`examples/minimal.yaml`](examples/minimal.yaml). Unknown keys are
rejected at every level.

```yaml
apiVersion: pai/v1
kind: DeploymentConfig
metadata:
  name: gpu-01
spec:
  target:
    host: 10.0.0.11
    ssh_user: ubuntu
    ssh_port: 22
  profile: single-server-production
  gpu:
    model: NVIDIA RTX PRO 6000 Blackwell
    count: 1
  model:
    id: Qwen/Qwen2.5-7B-Instruct
    revision: main
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-7B-Instruct/main
  runtime:
    engine: vllm
    image: vllm/vllm-openai:v0.6.3
    port: 8000
    tensor_parallel_size: 1
  gateway:
    port: 8080
    public_url: https://inference.example.com
  data_dir: /var/lib/pai
  secrets:
    env_file: /etc/pai/pai.env
  observability:
    enabled: true
    grafana_port: 3000
  tls:
    enabled: false
    mode: external
```

`${VAR}` and `${VAR:-default}` interpolation is supported. A secret-like
variable name (`*_PASSWORD`, `*_TOKEN`, `*_API_KEY`, …) cannot have a default.
Precedence is CLI flag > environment variable > configuration file > built-in
default.

Full field reference: [`docs/configuration.md`](docs/configuration.md).

## Usage

| Command | Purpose |
|---|---|
| `private-ai-kit profiles [--json]` | Supported profiles and roadmap entry |
| `private-ai-kit validate --config CONFIG [--json]` | Schema, interpolation, profile, GPU, port, secret validation |
| `private-ai-kit render --profile NAME --config CONFIG --output DIR [--dry-run] [--json]` | Deterministic bundle + manifest |
| `private-ai-kit deploy --profile NAME --config CONFIG [--dry-run] [--yes] [--inventory PATH]` | Render and run generated Ansible |
| `private-ai-kit health --config CONFIG [--json] [--timeout SECONDS] [--tls]` | HTTP, Docker, and optional TLS checks |
| `private-ai-kit status --config CONFIG [--json] [--timeout SECONDS]` | Read-only profile, release, compose, container, and health summary |
| `private-ai-kit upgrade --profile NAME --config CONFIG [--dry-run] [--yes] [--backup-dir DIR] [--skip-backup]` | Back up, pull, start, health, rollback |
| `private-ai-kit backup --config CONFIG --output DIR [--dry-run]` | PostgreSQL dump, rendered files, volume metadata, checksums |
| `private-ai-kit rollback --config CONFIG [--dry-run] [--yes]` | Explicit rollback to the recorded previous release |
| `private-ai-kit demo [--output DIR]` | Render and validate three profiles offline |
| `private-ai-kit version` | Version and runtime information |

Exit codes: `0` success, `1` operation failed, `2` health degraded/failing,
`3` configuration error, `4` unsupported profile or environment.

See [`docs/usage.md`](docs/usage.md) and [`docs/operations.md`](docs/operations.md).

## Integration

The kit is a deployment layer, not a replacement for the services it deploys:

- **Gateway** — `ghcr.io/oasabdul/private-inference-gateway:0.1.0`, configured
  with the `GatewayConfig` shape from `INTEGRATION.md`. A read-only keys file is
  mounted for local hash authentication.
- **Metering** — `ghcr.io/oasabdul/inference-usage-metering:0.1.0` on PostgreSQL
  and Redis; gateway receives `METERING_URL`.
- **Security** — `ghcr.io/oasabdul/inference-security:0.1.0` in `private-api`;
  gateway receives `SECURITY_URL`, both use shared PostgreSQL/Redis.
- **Observability** — Prometheus scrapes gateway, runtime, metering, security,
  node-exporter, and DCGM exporter. Grafana provisioning consumes dashboards from
  repository 04; dashboards are not duplicated.
- **Models** — local paths follow the artifact manager convention
  `/var/lib/pai/models/<publisher>/<model>/<revision>`. Model files are not
  copied by backups; use repository 08.
- **GPU readiness** — the `nvidia` role validates driver/toolkit; repository 01
  remains the tool for full node bootstrap and driver installation.

See [`docs/integration.md`](docs/integration.md) for exact variables and
[`INTEGRATION.md`](../INTEGRATION.md) in the collection root.

## Testing

```bash
uv run ruff check .
uv run pytest -m "not integration and not gpu" -q
uv run private-ai-kit demo
```

The default suite has no GPU, Docker daemon, or Ansible dependency. It validates
schema and profile rules, renders every profile, parses all YAML, verifies
determinism and manifests, checks no secret values leak, runs `docker compose
config` when available (skips otherwise), validates Ansible role structure,
exercises health checks against local mock HTTP servers, and tests upgrade
rollback with a fake runner.

`@pytest.mark.integration` covers real Compose/Ansible runs. `@pytest.mark.gpu`
covers real NVIDIA hosts. Neither runs by default. Details:
[`docs/testing.md`](docs/testing.md).

## Troubleshooting

Common questions about profiles, secrets, upgrades, rollback, and migrations are
answered in [`docs/faq.md`](docs/faq.md).

- `configuration file not found` / `environment variable 'X' is not set` — pass
  `--config` or set `PAI_CONFIG_FILE`; define interpolation variables.
- `docker compose config` fails — run `private-ai-kit render --dry-run` first and
  check the reported profile and duplicate port errors.
- `health` returns 2 with `unknown` for PostgreSQL/Redis — the rendered compose
  file was not found. Deploy first or set `DEPLOY_KIT_STATE_DIR`.
- `ansible-playbook is not installed` — install Ansible core on the controller;
  rendering and dry-run remain available.
- Runtime unhealthy — inspect `docker compose logs runtime`; first model load can
  take several minutes and the Compose start period is 5 minutes.

More in [`docs/troubleshooting.md`](docs/troubleshooting.md).

## Security

- No plaintext secrets in source, examples, rendered files, logs, or images.
- Rendered `.env.example` contains empty secret values.
- Gateway authentication keys are file-mounted read-only, mode `0600` required.
- Datastores and internal services are not published; only the gateway or Caddy
  exposes public ports.
- Containers are not privileged. DCGM exporter adds only `SYS_ADMIN`; node
  exporter uses host PID/mounts only in the monitored profile.
- Host hardening is opt-in and requires explicit confirmation variables; it never
  installs NVIDIA drivers silently and never changes SSH without confirmation.
- Docker root access can inspect container environment variables. Protect the
  host, restrict the docker group, and use a secrets manager for higher
  assurance. Software isolation is not physical isolation.

Report vulnerabilities per [`SECURITY.md`](SECURITY.md). Read
[`docs/security.md`](docs/security.md) and [`docs/secrets.md`](docs/secrets.md).

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Run lint, tests, demo, and the Ansible
syntax check before opening a pull request. Do not add Kubernetes, hardcoded
secrets, or unvalidated configuration keys. Near-term work and explicit
non-goals are listed in [`docs/roadmap.md`](docs/roadmap.md).

## Licence

Apache-2.0. Copyright 2026 Abdul Rahman. See [`LICENSE`](LICENSE).