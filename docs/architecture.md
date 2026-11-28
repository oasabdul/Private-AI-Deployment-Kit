# Architecture

## Design boundary

The kit deploys a single Docker host. It renders configuration and runs
Ansible; it does not implement inference, authentication, metering, or
observability services itself. Kubernetes, multi-node scheduling, and cluster
storage are out of scope in 0.1.0.

## Pipeline

```text
DeploymentConfig (pai/v1)
  │
  ├─ interpolate ${VAR}/${VAR:-default}          config.py
  ├─ Pydantic strict schema                       schemas.py
  ├─ profile/GPU/port/secret validation           validation.py
  ├─ resolve models and service toggles           stack.py
  │
  ├─ build Compose document                       compose.py
  ├─ build gateway/Prometheus configs             observability.py
  ├─ render Jinja2 templates + copy roles         renderer.py
  ├─ hash files + self-hashed manifest            manifest.json
  │
  ├─ write owned output directory                 renderer.write_bundle
  └─ run generated Ansible playbook               deploy.py
```

## Services and networks

Two bridge networks are created:

- `edge` — gateway public/exposure path and optional Caddy.
- `backend` — runtimes, gateway, datastores, metering, security, and monitoring.

The gateway attaches to both. Only the gateway (or Caddy) publishes a public
port. Runtime, Prometheus, Grafana, metering, security, and Alertmanager ports
bind to `127.0.0.1` for health checks and SSH tunnels. PostgreSQL and Redis are
never published.

Startup order uses Compose health conditions:

```text
runtime(s) healthy ──► gateway healthy ──► caddy (optional)
postgres healthy  ─┐
redis healthy     ─┴► metering / security healthy ──► gateway
prometheus healthy ──► grafana
```

Exporters start independently. Caddy is included only when Caddy TLS is selected.

## Service matrix

| Service | minimal | production | multi-model | private-api | monitored |
|---|---:|---:|---:|---:|---:|
| runtime(s) | 1 | 1 | 2+ | optional/external | 1 |
| gateway | ✓ | ✓ | ✓ | ✓ | ✓ |
| Caddy (optional TLS) | opt | opt | opt | opt | opt |
| PostgreSQL | | ✓ | | ✓ | |
| Redis | | ✓ | | ✓ | |
| metering | | ✓ | | ✓ | |
| security | | | | ✓ | |
| Prometheus | | ✓ | opt | | ✓ |
| Grafana | | ✓ | opt | | ✓ |
| Alertmanager | | | | | ✓ |
| node-exporter | | | | | ✓ |
| dcgm-exporter | | | | | ✓ |

## Persistent volumes

Project scoped and never deleted by the kit:

- `pai-postgres-data` — PostgreSQL PGDATA.
- `pai-redis-data` — Redis append-only file.
- `pai-prometheus-data` — Prometheus TSDB.
- `pai-grafana-data` — Grafana database/state.
- `pai-alertmanager-data` — Alertmanager state.
- `pai-caddy-data`, `pai-caddy-config` — Caddy certificates and config state.
- `pai-hf-cache` — Hugging Face model cache for non-local sources.

Model directories are bind-mounted read-only from `spec.model.path` or the
`spec.models[*].path` paths. They are not copied into volumes.

## Runtime wiring

- vLLM: entrypoint `python3 -m vllm.entrypoints.openai.api_server`, model source,
  served name, host, port 8000, tensor-parallel size, optional revision.
- SGLang: entrypoint `python3 -m sglang.launch_server` with equivalent flags.
- Each runtime reserves `tensor_parallel_size` NVIDIA devices via
  `deploy.resources.reservations.devices`.
- `shm_size: 16gb`; `ipc: host` only when tensor parallel > 1.
- Health check: Python `urllib` GET of `/health` with a 300 s start period.
- Model logs are never filtered or forwarded by the kit.

## Gateway wiring

`gateway/config.yaml` follows the collection `GatewayConfig` contract. The kit
sets auth enabled with a read-only keys-file mount, metrics, model aliases and
upstreams, and optional metering/security URLs. The gateway service is the only
component intended to receive external traffic. A public URL is documentation
and TLS-check input, not a Compose routing rule.

## Observability

Prometheus scrapes:

- itself;
- `gateway:8080/metrics`;
- each `runtime-<alias>:8000/metrics`;
- `metering:8081/metrics`, `security:8443/metrics` when present;
- `node-exporter:9100`, `dcgm-exporter:9400` in `monitored`.

Alert rules cover gateway/runtime down, sustained GPU saturation, and high GPU
memory. Alertmanager uses a deliberately empty default receiver; configure
routing before relying on notifications. Grafana provisioning points at
Prometheus and reads dashboards from a mounted directory. Dashboards are owned by
repository 04 and must be copied in by the operator.

DCGM exporter uses `cap_add: [SYS_ADMIN]` and a GPU reservation, not privileged
mode. Some profiling metrics may require additional NVIDIA configuration; this
is documented as a known limitation.

## Rendering and state

`render` builds all files in memory, hashes them, then writes a new manifest last.
The manifest is the ownership marker. Re-rendering an owned directory removes
only files listed in the previous manifest and keeps unknown user files.
Timestamps come from `SOURCE_DATE_EPOCH` when set; otherwise UTC now.

Upgrade state lives under `$DEPLOY_KIT_STATE_DIR/<config-name>/`:

```text
state.json                 current and previous release pointers
releases/<utc>-<hash>/     immutable rendered bundles
backups/pre-upgrade-.../   pre-upgrade backups
last_failed_upgrade.json   diagnostic record
```

Deployments created through Ansible land in `<data_dir>/deploy`. The first
upgrade can use that directory as the previous release when no local release is
recorded. Named volumes keep the same Compose project name across releases, so
data survives upgrades and rollbacks.

## Failure model

- Configuration and profile errors fail before any file or host change.
- Render errors leave the previous manifest in place, so integrity checks fail
  rather than silently accepting a partial bundle.
- Deploy failures retain the rendered bundle for inspection.
- Upgrade failures after containers start restore the previous Compose release,
  do not run `down`, do not pass `--volumes`, and do not automatically restore a
  database dump.
- Health failures are reported per check with no exception tracebacks.