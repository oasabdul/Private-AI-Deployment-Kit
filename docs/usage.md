# Usage

## Profiles

```bash
private-ai-kit profiles
private-ai-kit profiles --json
```

## Validate

```bash
private-ai-kit validate --config examples/minimal.yaml
private-ai-kit validate --config examples/minimal.yaml --json
```

Exit `0` valid, `3` invalid configuration, `4` unsupported profile or runtime
mode. Warnings are informational and do not fail validation.

## Render

```bash
private-ai-kit render \
  --profile single-server-production \
  --config my-deployment.yaml \
  --output ./rendered
```

Useful variants:

```bash
private-ai-kit render ... --dry-run          # plan only, writes nothing
private-ai-kit render ... --json             # manifest and file hashes
SOURCE_DATE_EPOCH=1735689600 private-ai-kit render ...  # reproducible
```

The output directory is owned by the kit only after `manifest.json` exists.
Non-empty unmanaged directories are refused. Re-rendering removes stale generated
files and preserves unrelated user files.

The generated bundle contains:

```text
compose.yaml
env/.env.example
gateway/config.yaml
prometheus/{prometheus,alerts,alertmanager}.yml   # when applicable
grafana/provisioning/...                          # when applicable
caddy/Caddyfile                                   # when applicable
ansible/{inventory.ini,playbook.yml,ansible.cfg,roles/...}
README.md
manifest.json
```

## Deploy

```bash
private-ai-kit deploy --profile minimal --config my-deployment.yaml --dry-run
private-ai-kit deploy --profile minimal --config my-deployment.yaml --yes
private-ai-kit deploy --profile minimal --config my-deployment.yaml \
  --inventory ./existing-inventory.ini --yes
```

`deploy` renders a self-contained bundle under the kit state directory, then runs
the generated `ansible-playbook`. It requires Ansible on the controller, SSH
access, and a target env file with mode 0600/0400. Dry-run requires none of those
except the configuration.

Ansible roles applied:

1. `common` — base packages, user, directories, sysctl, limits.
2. `docker` — Docker Engine repository, Compose plugin, daemon log rotation.
3. `nvidia` — driver validation and Container Toolkit (skipped when no local
   runtime).
4. `inference` — copy bundle, pull, `up -d --wait`, health checks.
5. `monitoring` — verify Prometheus/Grafana/Alertmanager when included.
6. `security` — disabled by default; explicit confirmation required.

## Status

```bash
private-ai-kit status --config my-deployment.yaml
private-ai-kit status --config my-deployment.yaml --json
private-ai-kit status --config my-deployment.yaml --timeout 10
```

`status` is strictly read-only: it never starts, stops, pulls, or writes
anything. It reports:

- the configured profile and Compose project name;
- the recorded state directory, current release, previous release, and whether
  the rendered bundle still verifies against `manifest.json`;
- the services the profile expects and the compose file that would be inspected;
- `docker compose ps` container state and health when Docker is available;
- a concise health summary derived from the containers, including stopped,
  unhealthy, starting, and missing services.

The database and HTTP probes are intentionally left to `health`; `status` stays
fast and can run from monitoring jobs that only need a snapshot. If Docker is not
available or no rendered compose file is recorded, container state and health are
reported as `unknown` rather than treated as a failure. `status` exits `0` when
the snapshot is collected; configuration and operational errors still return
`3` and `1`. `--timeout` controls the Docker command timeout in seconds
(default `5`, maximum `120`).

## Health

```bash
private-ai-kit health --config my-deployment.yaml
private-ai-kit health --config my-deployment.yaml --json
private-ai-kit health --config my-deployment.yaml --timeout 3
private-ai-kit health --config my-deployment.yaml --tls
```

Checks include gateway `/health` and `/ready`, runtime `/health` and
`/v1/models`, metering/security health, Prometheus `/-/healthy`, Grafana
`/api/health`, and PostgreSQL/Redis through `docker compose exec`. `--tls` adds
certificate expiry for `gateway.public_url`.

Exit codes: `0` all ok, `2` warning/error/unknown, `3` configuration error,
`1` operation failure before checks could run.

The compose file used for database checks is the current release under
`DEPLOY_KIT_STATE_DIR`, falling back to `<data_dir>/deploy/compose.yaml`. If
neither exists, Docker checks report `unknown`.

## Backup

```bash
private-ai-kit backup --config my-deployment.yaml --output /var/backups/pai/2026-11-28
private-ai-kit backup --config my-deployment.yaml --output ... --dry-run
```

The output directory must be new or empty. It receives a PostgreSQL dump (when
the profile has PostgreSQL), the source config, rendered files, named-volume
metadata, `metadata.json`, and `checksums.sha256`. Secret files (`.env`, keys,
PEMs) are excluded. Model files are not copied.

## Upgrade

```bash
private-ai-kit upgrade \
  --profile single-server-production \
  --config my-deployment.yaml \
  --backup-dir /var/backups/pai \
  --dry-run

private-ai-kit upgrade ... --yes
```

The upgrade:

1. finds the previous rendered release;
2. takes a pre-upgrade backup unless `--skip-backup`;
3. renders and stores a new release;
4. pulls images;
5. runs `docker compose up -d --wait --wait-timeout 300 --remove-orphans`;
6. runs health checks;
7. promotes the new release only after success.

On start or health failure it converges back to the previous release, then exits
1 with the backup path. It never runs `down`, never passes `--volumes`, and never
restores the database automatically. See [`upgrade-rollback.md`](upgrade-rollback.md).

## Rollback

```bash
private-ai-kit rollback --config my-deployment.yaml --dry-run
private-ai-kit rollback --config my-deployment.yaml --yes
```

Explicit rollback restores the recorded previous release, health-checks it, and
updates the state pointer. It also never deletes volumes.

## Demo

```bash
private-ai-kit demo
private-ai-kit demo --output ./demo-output
```

Renders `minimal`, `single-server-production`, and `monitored`, then runs
`docker compose config` when the CLI is available. No daemon, GPU, or Ansible is
required.

## Version

```bash
private-ai-kit version
```

## JSON and automation

`validate`, `render`, `profiles`, `health`, and `status` support `--json` on
stdout. Errors with `--json` use a structured envelope:

```json
{
  "error": {
    "type": "invalid_config_error",
    "code": "config_invalid",
    "message": "deployment configuration is invalid",
    "details": ["spec.runtime.port: ..."]
  }
}
```

Human diagnostics go to stderr; stdout is reserved for machine output when
`--json` is used.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success / all health checks ok |
| 1 | operation failed (deploy, backup, upgrade, rollback) |
| 2 | health degraded, warning, error, or unknown |
| 3 | configuration error |
| 4 | unsupported profile or environment |