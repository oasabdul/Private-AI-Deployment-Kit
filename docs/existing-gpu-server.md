# Existing GPU server

Use this path when the host already runs NVIDIA drivers and Docker. The kit can
adopt the host without reinstalling drivers.

## 1. Verify the host

```bash
nvidia-smi
docker version
docker compose version
df -h /var/lib/pai 2>/dev/null || df -h /var
free -h
```

The `nvidia` role refuses to install or upgrade drivers. If `nvidia-smi` fails,
stop and fix the driver first with repository 01 or your vendor process.

## 2. Decide what to adopt

- **Existing Docker only** — the `docker` role is idempotent; it adds the official
  repository and rewrites `/etc/docker/daemon.json` for log rotation. Back up
  the existing daemon config or set `pai_docker_daemon_base`/disable the role if
  you have conflicting settings.
- **Existing containers on ports 8000/8080/9090/3000** — choose different
  `runtime.port`, `gateway.port`, `observability.prometheus_port`, and
  `observability.grafana_port`. Validation rejects duplicates within the kit but
  cannot see unrelated host processes.
- **Existing reverse proxy** — set `tls.enabled: true`, `tls.mode: external`, and
  point the proxy at `127.0.0.1:<gateway.port>` (or firewall the public port).
  Do not deploy Caddy simultaneously on 80/443.
- **Existing PostgreSQL/Redis** — the kit's profiles deploy their own datastores.
  There is no external-database mode in 0.1.0; use `private-api` only for an
  external *runtime*, not external databases.

## 3. Check port ownership

```bash
sudo ss -ltnp | grep -E ':(80|443|3000|8000|8080|8081|8443|9090|9093)\b'
```

Set the config ports accordingly. Duplicate kit ports fail validation with a
message naming both services.

## 4. Models already on disk

Point `model.path` at the existing directory, owned and readable by the `pai`
user. The runtime bind-mounts it read-only; no copy is made. Do not place secrets
inside the model directory.

## 5. Deploy only inference

```bash
cp examples/minimal.yaml existing-host.yaml
$EDITOR existing-host.yaml
private-ai-kit validate --config existing-host.yaml
private-ai-kit deploy --profile minimal --config existing-host.yaml --yes
```

If Docker and the toolkit are already correct, the `docker`/`nvidia` roles still
validate configuration and report changed only when managed files differ.

## 6. Preserve current workloads

The kit uses a dedicated Compose project named `pai-<metadata.name>`. It does not
run `docker compose down` and the inference role converges only its own project.
Caddy binds host ports 80/443; skip Caddy if another proxy owns them.

## 7. Existing monitoring

The kit can deploy Prometheus/Grafana in its own project, or use `minimal` and
scrape the gateway/runtime from your existing Prometheus. In the latter case,
add scrape targets:

```yaml
- job_name: pai-gateway
  static_configs:
    - targets: ["10.0.0.11:8080"]
```

Gateway/runtime ports bound to `127.0.0.1` are not reachable from another host.
For external scraping, either publish metrics privately or run the scrape on the
host and use remote write. This is a deliberate security default.

## 8. Rollback safety

Before changing an existing host, record its current state:

```bash
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}'
sudo cp /etc/docker/daemon.json /etc/docker/daemon.json.pre-pai
```

The kit's upgrade rollback only manages its own rendered releases. It cannot
restore containers or daemons it did not create.