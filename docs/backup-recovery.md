# Backup and recovery

## What the kit backs up

`private-ai-kit backup --config CONFIG --output DIR` writes a new directory:

```text
metadata.json
checksums.sha256
volumes.json
database/pai.sql                 # when PostgreSQL is in the profile
files/deployment.yaml
files/rendered/...               # rendered bundle, minus secret files
```

- PostgreSQL: `pg_dump -U pai -d pai --no-owner --no-privileges` through
  `docker compose exec -T postgres`.
- Rendered files: compose, gateway config, Prometheus/Grafana config, Ansible
  roles/playbook, manifest, README.
- Volume metadata: `docker volume ls` filtered by the Compose project and
  `docker volume inspect` JSON for each volume.
- Config: the original YAML, not the interpolated secret values.
- Checksums: SHA-256 for every backup file except `checksums.sha256` itself.

Excluded on purpose:

- `.env` and `.env.*` except `.env.example`.
- `*.pem`, `*.key`, `*.crt`.
- `gateway_keys.yaml`, `id_rsa`, `id_ed25519`.
- Model files (large). Use repository 08 for model artifacts.
- Docker volume contents (recorded only). Use host/volume snapshots.

The output directory must be new or empty. Existing backups are never
overwritten.

## Dry run

```bash
private-ai-kit backup --config deployment.yaml --output /var/backups/pai/2026-11-28 --dry-run
```

No directory is created and no Docker command runs. The rendered source may be
reported as not found; an actual backup requires a deployed/rendered bundle.

## Running on the server

The CLI must reach Docker and the rendered compose file. Typically:

```bash
sudo DEPLOY_KIT_STATE_DIR=/var/lib/pai/kit-state \
  private-ai-kit backup --config /etc/pai/deployment.yaml \
  --output /var/backups/pai/2026-11-28
```

If state is absent, the backup falls back to
`<data_dir>/deploy/compose.yaml`; if neither exists, it refuses rather than
producing an incomplete archive.

Backups may contain customer data and password hashes. Set restrictive
permissions and encrypt at rest off-host.

## Verification

```bash
cd /var/backups/pai/2026-11-28
sha256sum -c checksums.sha256
python -c 'import json; print(json.load(open("metadata.json"))["database"])'
```

`verify_backup` in the Python API performs the same checksum verification.

## PostgreSQL restore

Prefer restoring into a staging database first.

```bash
# Stop writers
sudo docker compose --env-file /etc/pai/pai.env \
  -f /var/lib/pai/deploy/compose.yaml stop gateway metering security

# Restore (destructive; confirm)
sudo docker compose --env-file /etc/pai/pai.env \
  -f /var/lib/pai/deploy/compose.yaml exec -T postgres \
  psql -U pai -d pai < database/pai.sql

# Start writers
sudo docker compose --env-file /etc/pai/pai.env \
  -f /var/lib/pai/deploy/compose.yaml start gateway metering security
private-ai-kit health --config /etc/pai/deployment.yaml
```

The dump is logical, not point-in-time. Data written after the dump is lost.
Restoring during a running upgrade requires a maintenance window and a second
backup.

## Volume recovery

`volumes.json` tells you which volumes existed and their labels. It is not a
volume copy. To restore volume data:

1. Provision the host and Docker.
2. Recreate the Compose project/volumes by starting the stack or `docker volume
   create` with the same names.
3. Restore filesystem snapshots into the volumes using Docker or host tooling.
4. Start with `docker compose up -d --wait`.
5. Verify database/service consistency before serving traffic.

The kit does not implement volume snapshots because filesystem and storage
backends differ. Document your mechanism and test it.

## Model recovery

Model files are excluded. Recreate them with repository 08 using the same model
id/revision, or copy from a verified artifact store. The rendered manifest records
image tags, not model file checksums. Keep model revision records in your
catalogue.

## Host-loss recovery checklist

- [ ] New GPU host with supported driver and toolkit verified.
- [ ] Docker and Compose installed.
- [ ] SSH access and sudo restored.
- [ ] Application env file restored from secrets manager with mode 0600.
- [ ] Gateway keys file restored with mode 0600.
- [ ] Model files staged at the configured paths (or HF token available).
- [ ] Latest PostgreSQL dump and volume snapshots available.
- [ ] Render and deploy the same config; verify manifest hash.
- [ ] Restore database/volumes before exposing traffic.
- [ ] `private-ai-kit health --json` exit 0.
- [ ] Rotate any secrets that may have been exposed with the lost host.

## Retention

Suggested baseline:

- daily backups retained 14 days;
- weekly retained 8 weeks;
- monthly retained 12 months;
- one copy off-site and encrypted;
- periodic restore drill.

Adjust to policy. The kit does not schedule backups; use cron, systemd timers, or
your platform scheduler.