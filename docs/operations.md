# Operations

This document covers day-two operation of a deployed stack: restart survival,
logs, volumes, health, backups, upgrades, rollback, disaster recovery, and secret
rotation.

## Restart survival

- Docker is enabled at boot by the `docker` role.
- Every service uses `restart: unless-stopped`.
- PostgreSQL, Redis, Prometheus, Grafana, Alertmanager, Caddy, and the HF cache use
  named volumes.
- Runtimes bind-mount model directories read-only.
- Compose `depends_on` health conditions restore startup order after a reboot.
- Model load can take minutes; health checks have a 300 s start period.

Verify after reboot:

```bash
ssh <target> 'docker compose --env-file /etc/pai/pai.env \
  -f /var/lib/pai/deploy/compose.yaml ps'
private-ai-kit health --config deployment.yaml
```

## Log locations

- Container logs: Docker `json-file` driver, rotated at 50 MB × 5.
- Host logs under `/var/log/pai` (created by the `common` role; the kit does not
  currently write there).
- Prometheus metrics and alert history: `pai-prometheus-data`.
- Grafana audit/state: `pai-grafana-data`.
- Ansible output is not persisted by the kit; capture it in CI or a terminal log.

```bash
docker compose -f /var/lib/pai/deploy/compose.yaml logs -f --tail=200 gateway
docker compose -f /var/lib/pai/deploy/compose.yaml logs -f runtime
```

Do not enable request-body logging in the gateway or runtime. Prompts and
completions must not be logged.

## Volume layout

| Volume | Used by | Contains |
|---|---|---|
| `<project>_pai-postgres-data` | PostgreSQL | tenants, keys metadata, metering records |
| `<project>_pai-redis-data` | Redis | cache/queue, append-only file |
| `<project>_pai-prometheus-data` | Prometheus | metrics TSDB |
| `<project>_pai-grafana-data` | Grafana | dashboards state, users, settings |
| `<project>_pai-alertmanager-data` | Alertmanager | silences, notification log |
| `<project>_pai-caddy-data/config` | Caddy | certificates and autosaved config |
| `<project>_pai-hf-cache` | runtimes | Hugging Face downloads |

List:

```bash
docker volume ls --filter label=com.docker.compose.project=pai-gpu-01
```

Never use `docker compose down --volumes` on a production stack. The kit never
does.

## Health monitoring

Run periodically from cron/systemd timer on the host:

```bash
/usr/local/bin/private-ai-kit health --config /etc/pai/deployment.yaml --json
```

Exit 2 covers warning/error/unknown. Send JSON to your monitoring system. The
`monitored` profile also alerts from inside Prometheus.

## Backup policy

- Take a backup before every upgrade (the upgrade command does this by default).
- Keep at least one backup off the host.
- PostgreSQL dumps are logical and restorable with `psql`; they are not
  point-in-time recovery backups.
- Named volume metadata is recorded, not copied. For volume-level disaster
  recovery, snapshot the host or use filesystem/volume backups.
- Model files are not included. Re-download or restore from repository 08.
- Test restore in a staging environment. A backup that has never been restored is
  unproven.

See [`backup-recovery.md`](backup-recovery.md).

## Upgrade policy

- Pin image tags and model revisions.
- Preview with `--dry-run`.
- Read release notes for schema-breaking service changes.
- Schedule a window; `up -d` recreates changed containers and interrupts requests.
- After upgrade, inspect health and logs, then delete old releases only when
  confident.

See [`upgrade-rollback.md`](upgrade-rollback.md).

## Rollback

Explicit rollback is available after a successful upgrade:

```bash
private-ai-kit rollback --config deployment.yaml --dry-run
private-ai-kit rollback --config deployment.yaml --yes
```

Automatic rollback occurs during upgrade when pull/start/health fails after a
change. Pull failure does not touch running containers.

## Disaster recovery

Scenarios:

1. **Container loss** — `docker compose up -d --wait` recreates from images and
   volumes. Use the rendered compose file.
2. **Host loss** — provision a new GPU host, install Docker/toolkit, restore the
   application env and gateway keys from your secrets manager, restore the latest
   PostgreSQL dump and any volume snapshots, stage model files, then render and
   deploy. Health checks confirm.
3. **Database corruption** — stop gateway/metering/security, restore PostgreSQL
   from a dump into the `pai` database, verify schema compatibility, restart.
   This is destructive; confirm and have a second copy.
4. **Accidental volume deletion** — recover from host snapshots. The kit cannot
   reconstruct database or metrics data from rendered files.

`private-ai-kit backup` intentionally does not copy volumes. Document your
volume snapshot mechanism separately.

## Secret rotation

| Secret | Rotation |
|---|---|
| `POSTGRES_PASSWORD` | Change in PostgreSQL and the env file together, then restart dependent services; use `ALTER ROLE`. |
| `REDIS_PASSWORD` | Change Redis config and dependent env URLs together; restart. |
| `GRAFANA_ADMIN_PASSWORD` | Change in Grafana UI or env, then restart Grafana. |
| `HF_TOKEN` | Update env file and restart runtimes; tokens are referenced, never rendered. |
| Gateway API keys | Update the mounted keys file atomically (`install` to temp then rename), then reload/restart the gateway. |

After rotation, verify `private-ai-kit health`. Old backups may contain the old
database password inside dumps only if it was stored in application tables; the
kit's env file is not archived.

## Time synchronization

The `common` role sets the timezone but does not configure NTP. Ensure `systemd-
timesyncd` or chrony is healthy; TLS, tokens, and metrics depend on accurate time.

## Capacity

Use repository 10 for diagnostics and repository 05 for benchmarks. The kit's
health checks do not measure throughput or queue latency.

## Cleanup

To retire a deployment, first back up, then explicitly remove only that Compose
project's containers and volumes after confirmation:

```bash
docker compose -p pai-gpu-01 down
# Destructive; only after a verified backup:
docker volume rm pai-gpu-01_pai-postgres-data ...
```

The kit never runs these commands for you.