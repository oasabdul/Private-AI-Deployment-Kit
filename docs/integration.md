# Integration

The kit composes the services from the private AI infrastructure collection
through documented interfaces. Each repository remains independent; this page
records the assumptions this kit makes. Verify exact schemas against the owning
repository before production.

## Gateway (repository 03)

- Image: `ghcr.io/oasabdul/private-inference-gateway:0.1.0` (overridable with an
  explicit tag/digest).
- Config: `gateway/config.yaml`, `apiVersion: pai/v1`, `kind: GatewayConfig`.
- Auth: local keys file mounted at `/etc/pai/secrets/<keys_file>`; format owned
  by repository 03. Auth is enabled by default.
- Metrics: `gateway:8080/metrics`.
- Health: `/health`, `/ready`.
- Metering: `METERING_URL=http://metering:8081` when included; the generated
  gateway config also declares metering enabled.
- Security: `SECURITY_URL=http://security:8443` when included. For `private-api`,
  the generated gateway config uses `auth.mode: security-service` and
  `auth.security_service_url: http://security:8443`, matching repository 03's
  `GatewayConfig` schema. The local keys-file mode is used otherwise.

Do not put secrets in the config. The generated `gateway/config.yaml` is
validated against repository 03's Pydantic schema in the collection integration
checks.

## Runtime manager (repository 02)

The kit deploys vLLM/SGLang directly with Compose rather than invoking the
runtime manager. The runtime manager can adopt the same endpoints:

```json
{
  "model_alias": "chat",
  "engine": "vllm",
  "base_url": "http://127.0.0.1:8000",
  "health_url": "http://127.0.0.1:8000/health",
  "metrics_url": "http://127.0.0.1:8000/metrics",
  "model_id": "Qwen/Qwen2.5-7B-Instruct@main"
}
```

Runtime ports are bound to `127.0.0.1` on the host. The runtime manager running
on the same host can reach them; remote managers cannot. Do not expose runtime
ports publicly.

## Observability (repository 04)

- Prometheus scrapes gateway, runtimes, metering/security, node-exporter, and
  DCGM exporter.
- Grafana provisioning is generated, but dashboards are not duplicated. Copy JSON
  dashboards from repository 04 into `<bundle>/grafana/dashboards/` before
  deploying, or import them afterward.
- Loki, Tempo, and the OpenTelemetry Collector are not part of 0.1.0 profiles.
  Use repository 04's integration guidance if needed.
- `PROMETHEUS_URL` can point diagnostics/benchmark at this stack.

## Model artifact manager (repository 08)

Local model paths use:

```text
/var/lib/pai/models/<publisher>/<model>/<revision>
```

The kit bind-mounts the path read-only and records the path and revision in the
rendered README. It does not verify checksums or manifests. Use repository 08 to
download, verify, and back up model artifacts. For Hugging Face sources, the
runtime downloads into the `pai-hf-cache` volume; this is less reproducible than a
verified local artifact.

## Metering (repository 07)

- Image: `ghcr.io/oasabdul/inference-usage-metering:0.1.0`.
- Env: `DATABASE_URL`, `REDIS_URL`, `PAI_LOG_LEVEL`, `PAI_LOG_FORMAT`,
  `PAI_SERVICE_NAME`.
- Health: `/health` on port 8081.
- The gateway receives `METERING_URL` and `METERING_API_KEY`. Provision the
  ingest key with repository 07's `usage-metering create-key --tenant ... --scope
  ingest` command and place it in `pai.env`; the generated gateway config uses
  `metering.api_key: ${METERING_API_KEY}` so the value is never rendered.
- The kit assumes the image defaults to port 8081 and the `pai` database/user.
  Verify repository 07's contract; configuration can be supplied through a
  Compose override if it differs.

## Security (repository 11)

- Image: `ghcr.io/oasabdul/inference-security:0.1.0`.
- Database: a separate `pai_security` database on the same PostgreSQL instance,
  created by `postgres/init.sql` on first initialization. The service receives
  `SECURITY_DATABASE_URL`; the one-shot `security-migrate` service applies
  migrations with `--no-bootstrap`.
- Env: `SECURITY_DATABASE_URL`, `DATABASE_URL`, `REDIS_URL`, logging, and a
  read-only secrets mount.
- Health: `/health` on port 8443.
- The gateway reaches it at `http://security:8443` using
  `auth.mode: security-service`.
- Tenant/key administration and OPA policies are owned by repository 11. The kit
  deploys the service but does not configure every policy. The security
  migration deliberately does not print a bootstrap admin key; create the first
  system tenant/admin key explicitly with repository 11's CLI after deployment.
- For an existing PostgreSQL volume, create the `pai_security` database manually
  before upgrading; the init script runs only on an empty data directory.

## Diagnostics (repository 10) and benchmark (repository 05)

Point them at the gateway and Prometheus:

```bash
export GATEWAY_URL=https://inference.example.com
export PROMETHEUS_URL=http://127.0.0.1:9090
```

Prometheus is localhost-bound; run diagnostics on the host or use an SSH tunnel.
The kit does not run benchmarks or collect capacity data.

## GPU bootstrap (repository 01)

The kit's `nvidia` role validates the driver/toolkit and refuses driver
installation. Use repository 01 for full node bootstrap, driver installation, and
readiness reports. The integration point is `nvidia-smi` plus the NVIDIA
Container Toolkit repository.

## Shared contracts used

- `apiVersion: pai/v1` config conventions.
- `PAI_LOG_LEVEL`, `PAI_LOG_FORMAT`, `PAI_CONFIG_FILE`, `PAI_SERVICE_NAME`.
- `GATEWAY_URL`, `METERING_URL`, `PROMETHEUS_URL`, `DATABASE_URL`, `REDIS_URL`,
  `HF_TOKEN`, `NVIDIA_VISIBLE_DEVICES`.
- `/health`, `/ready`, OpenAI-compatible endpoints and error envelopes.
- Prometheus text metrics with `pai_` custom prefixes and native DCGM/vLLM names.
- Docker image naming `ghcr.io/oasabdul/<repository>:<version>`.

## Known integration gaps

- Exact env schemas for metering/security images are assumptions; verify.
- Gateway `security` config block may need updating for repository 03's final
  schema.
- Dashboard files are not shipped.
- No Loki/tracing in 0.1.0.
- No external PostgreSQL/Redis mode.
- No automatic model artifact verification.
- No multi-node integration.