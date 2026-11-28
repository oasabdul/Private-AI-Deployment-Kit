# Deployment profiles

Five profiles are supported. `multi-node` is a documented roadmap entry and the
CLI refuses it with exit code 4.

| Profile | Purpose | Services |
|---|---|---|
| `minimal` | One GPU, one local model, gateway | vLLM runtime, gateway |
| `single-server-production` | Production single host with state and monitoring | runtime, gateway, PostgreSQL, Redis, metering, Prometheus, Grafana, optional Caddy |
| `multi-model` | Several models on one host | 2–16 runtimes, gateway, optional Prometheus/Grafana |
| `private-api` | API/control plane, external or local runtime | gateway, security, metering, PostgreSQL, Redis, optional runtime |
| `monitored` | Inference plus full observability | runtime, gateway, Prometheus, Grafana, Alertmanager, node-exporter, DCGM exporter |

## Hardware envelopes

These are minimums for the documented model sizes, not guarantees. Measure with
repository 05 and plan capacity with repository 10.

| Profile | GPU | System RAM | Disk |
|---|---|---|---|
| `minimal` | 1 GPU ≥24 GB VRAM (7B FP16) | 32 GB | 200 GB |
| `single-server-production` | 1–2 GPUs, ≥48 GB total (13B–32B) | 64 GB | 1 TB NVMe |
| `multi-model` | ≥2 GPUs; total TP size must fit | 96 GB | 2 TB |
| `private-api` | none external; runtime requirements when included | 8 GB control plane | 100 GB control plane |
| `monitored` | 1–2 GPUs, ≥24 GB VRAM | 64 GB | 1 TB |

Supported GPUs: RTX PRO 6000 Blackwell, H200, B200, DGX/HGX systems, DGX Spark
(arm64), and other CUDA 12.x-capable NVIDIA GPUs. Driver installation is not
automated.

## Software prerequisites

- Ubuntu 22.04/24.04 or RHEL 9, x86_64 or aarch64.
- NVIDIA driver and `nvidia-smi` verified.
- Docker Engine 25+ and Compose v2 (or let the `docker` role install them).
- SSH with sudo; systemd.
- Python 3.11+ and Ansible core ≥2.15 on the controller (Ansible not needed for
  render/demo).
- Model files staged under `/var/lib/pai/models/<publisher>/<model>/<revision>`
  or a Hugging Face token for downloadable models.

## minimal

- `observability.enabled` must be false.
- `runtime.mode` must be included; model source must be local.
- Exactly one model and `gpu.count ≥ 1`.
- Runtime and gateway ports bind locally/publicly respectively; no database,
  metering, observability, or persistent server state beyond the HF cache.
- TLS is external; add a reverse proxy before public exposure.
- First upgrade can fall back to `<data_dir>/deploy` as the previous release.

Use when evaluating on one workstation or a single isolated GPU server.

## single-server-production

- Requires `observability.enabled: true`; includes metering, PostgreSQL, Redis.
- One model, one runtime, one gateway.
- Prometheus and Grafana are bound to `127.0.0.1`; use SSH tunnels.
- Caddy can terminate TLS on 80/443 with `tls.mode: caddy` and a real email.
- Backups include a PostgreSQL dump; upgrades never restore it automatically.

Use for a small production deployment with one server and one primary model.

## multi-model

- Requires 2–16 models with unique aliases and distinct ports.
- Each model can choose vLLM or SGLang and its own image, port, and TP size.
- The sum of TP sizes must not exceed `gpu.count`.
- Observability is optional; when enabled it includes Prometheus and Grafana
  (not the exporter set from `monitored`).
- The gateway routes by alias to `runtime-<alias>:8000`.

This profile shares GPUs between services by reserving each runtime's device
count. Verify actual GPU sharing and memory fit with your runtime versions;
concurrent models can compete for memory. For strict isolation use one model per
GPU and size TP explicitly.

## private-api

- Gateway, security service, metering, PostgreSQL, and Redis.
- `runtime.mode: external` points at an OpenAI-compatible upstream; the kit does
  not manage that runtime and health-checks availability only through the
  gateway.
- `runtime.mode: included` deploys a local runtime and requires GPUs.
- One model mapping in either mode.
- Observability is forbidden; use the external platform's monitoring or repo 04.
- The security service is deployed but its internal configuration is owned by
  repository 11. The kit supplies `DATABASE_URL`, `REDIS_URL`, logging, and a
  read-only secrets mount. Verify repository 11's env contract before production.

## monitored

- Requires observability and one local runtime/model.
- Includes Prometheus, Grafana, Alertmanager, node-exporter, and DCGM exporter.
- Alertmanager has a null receiver by default. Configure email/webhook routing.
- DCGM exporter uses `SYS_ADMIN` capability, not privileged mode. Some metrics may
  need additional NVIDIA configuration.
- Loki/tracing are not included in 0.1.0; use repository 04 integration guidance.

## Selecting a profile

| Need | Profile |
|---|---|
| Try a model on one GPU | `minimal` |
| One production model with metering and dashboards | `single-server-production` |
| Chat + code + embeddings on one host | `multi-model` |
| Gateway/security control plane in front of an existing runtime | `private-api` |
| GPU observability as the priority | `monitored` |
| Multiple hosts / scheduler | not supported; see [`multi-node-roadmap.md`](multi-node-roadmap.md) |