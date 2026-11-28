# Troubleshooting

## Configuration

**`configuration file not found`**
Pass `--config PATH` or set `PAI_CONFIG_FILE`. Paths are expanded with `~`.

**`environment variable 'X' is not set and has no default`**
Add the variable to the shell or provide a non-secret default `${X:-value}`. Secret-
like variables cannot have defaults; supply them through the deployment env file.

**`spec.runtime.mystery: extra inputs are not permitted`**
Unknown keys are rejected by design. Remove the key or add a documented field.

**`host port 8000 is assigned to multiple services`**
Two services would publish the same host port. Change `gateway.port`,
`runtime.port`, `model.port`, `observability.prometheus_port`,
`observability.grafana_port`, or free the host port. Metering (`8081`) and
security (`8082`) are fixed; Alertmanager uses `9093`.

**`profile 'minimal' does not include observability`**
Set `observability.enabled: false`, or choose a profile that includes monitoring.

**`profile 'single-server-production' requires observability.enabled: true`**
Enable observability or choose `minimal`/`multi-model`.

**`runtime.mode 'external' is only supported by the 'private-api' profile`**
Use `private-api` for an external runtime, or set `runtime.mode: included` and
provide GPU settings.

**`total tensor-parallel size N exceeds gpu.count`**
Reduce TP or increase `gpu.count`. The kit enforces the sum across all models.

**`gateway.public_url must use https when tls.enabled is true`**
Use an `https://` public URL or disable the kit's TLS handling and terminate TLS
externally while keeping the URL http for internal checks. Prefer HTTPS.

**`tls.email is required for Caddy automatic TLS`**
Set a real operational email for ACME, or use `mode: external` with your proxy.

## Rendering

**`refusing to overwrite non-empty unmanaged directory`**
Choose an empty directory. If it is a previous kit output, ensure `manifest.json`
exists and is unmodified.

**`docker compose config` fails**
Run the command yourself with `--env-file`:

```bash
docker compose --env-file rendered/env/.env.example -f rendered/compose.yaml config
```

Empty secret values are fine for config validation. Compose warnings about unset
variables usually mean the env file is missing names; compare with
`rendered/env/.env.example`.

**Render output differs every time**
Set `SOURCE_DATE_EPOCH` for reproducible timestamps in `manifest.json`. Without
it, the timestamp intentionally reflects render time.

**Manifest hash mismatch**
A file was edited after rendering. Re-render, or restore the file. Do not accept a
tampered bundle.

## Deploy

**`ansible-playbook is not installed`**
Install Ansible core on the controller (`uv tool install ansible-core`). Run
`--dry-run` if you only need the rendered plan.

**Ansible cannot connect**
Check host, user, port, SSH key, and sudo. The inventory uses
`StrictHostKeyChecking=accept-new`; confirm the fingerprint. Test manually:

```bash
ssh -p 22 ubuntu@10.0.0.11 sudo true
```

**`deployment env file not found`**
Create the env file on the target before deploy. The CLI checks this before
running Ansible. It never generates secrets.

**`must not be readable by group or others`**
`chmod 0600 /etc/pai/pai.env`.

**The `nvidia` role fails on `nvidia-smi`**
The driver is missing or broken. Install/fix it manually or with repository 01.
The kit intentionally refuses driver installation.

**Docker daemon fails after `daemon.json`**
Validate JSON and runtime paths. Docker tolerates a declared but missing nvidia
runtime binary for non-GPU containers, but GPU containers fail until the toolkit
is installed. Check `journalctl -u docker`.

## Health

**Exit 2 with `unknown` for PostgreSQL/Redis**
The compose file was not found. Deploy first or set `DEPLOY_KIT_STATE_DIR` so the
current release is discoverable. `health` does not render implicitly.

**Exit 2 with `connection refused`**
The service is not listening on `127.0.0.1:<port>`. Check `docker compose ps` and
logs. If using Caddy, the gateway still binds localhost; check the gateway
container.

**Gateway `/health` ok but `/ready` 503**
The gateway cannot reach an upstream or a dependency. Check runtime health:
`docker compose exec -T runtime python3 -c ...` or simply
`curl 127.0.0.1:8000/health`. Check gateway logs for upstream/auth errors.

**Runtime health `warning: response is not JSON`**
Some runtimes return plain text at `/health`. The kit marks it warning to respect
the collection contract. Prefer an image that returns the documented JSON.

**Health timeout**
Increase `--timeout`, but first check model load time and host load. A timeout is
not fixed by hiding it; the 300 s Compose start period is separate.

**TLS check fails**
The certificate may be expired, self-signed, or hostname-mismatched. `health
--tls` uses system trust and does not skip verification. Use a trusted
certificate; do not disable verification in production.

## Upgrade/rollback

**`upgrade requires a previous rendered release`**
Deploy/render first, or point `DEPLOY_KIT_STATE_DIR` at the state used for prior
upgrades. The fallback `<data_dir>/deploy/compose.yaml` must exist.

**`image pull failed; the running release was not changed`**
Fix registry access/credentials. No rollback is attempted because containers were
not changed. The new release remains under state for inspection.

**`new release failed health checks; rolled back`**
Inspect the error details and the pre-upgrade backup path. The previous release is
running; database changes may already have occurred. Follow
[`upgrade-rollback.md`](upgrade-rollback.md) before restoring data.

**`rollback also failed`**
The host may lack resources or Docker may be unhealthy. Use the backup path and
manual Compose commands. Do not delete volumes.

**Rollback after `--remove-orphans`**
It removes containers only. Named volumes and model bind mounts remain.

## Backup/recovery

**`no rendered deployment found to archive`**
Backup needs a rendered compose file. Render/deploy first, or run backup on the
server where `<data_dir>/deploy` exists.

**`backup output directory is not empty`**
Use a new timestamped directory. The kit never overwrites backups.

**`PostgreSQL dump failed`**
Check the container is running and `pg_dump` exists in the image; check disk space
and credentials. The partial backup directory is removed.

**`cannot list Docker volumes`**
Docker daemon/socket access is missing. Run as a user with Docker access or via
sudo. Volume metadata is required; the kit does not silently skip it.

## Observability

**Grafana shows no dashboards**
Copy repository 04 dashboards into `<bundle>/grafana/dashboards/` before render or
redeploy. Provisioning is present; dashboards are intentionally not duplicated.

**Prometheus has targets down**
Check service names (`gateway`, `runtime`, `metering`, etc.), network membership,
and metrics endpoints. Runtimes expose `/metrics` after startup. DCGM exporter
may fail without NVIDIA permissions.

**Alertmanager receives nothing**
The default receiver is intentionally empty. Configure email/webhook in
`prometheus/alertmanager.yml`, re-render, and redeploy. Alerts still appear in
Prometheus without a receiver.

## Demo

**`docker CLI not found; skipped docker compose config`**
The demo still renders bundles. Install Docker with Compose v2 to enable config
validation; no daemon is required.

**Demo output path left behind**
Without `--output`, the demo uses a temporary directory. Use `--output DIR` to
keep and inspect the bundles. The path is printed.

## Getting help

Include:

- kit version (`private-ai-kit version`);
- profile and a secrets-redacted config;
- exit code and full error details;
- `docker compose ps` and relevant logs;
- whether Docker/Ansible were involved.

Do not include env files, gateway keys, prompts, or completions.