# Upgrade and rollback

## Model

Upgrade is a local server operation: it renders a new release, pulls images,
runs `docker compose up -d --wait`, health-checks, and promotes the release. If
the new release fails after containers may have changed, the previous compose
release is brought back up.

The Compose project name is stable (`pai-<metadata.name>`), so named volumes are
reused. The kit never runs `docker compose down`, never passes `--volumes`, and
never deletes data.

## Preconditions

- The deployment is running and reachable.
- The target `spec.secrets.env_file` exists with mode 0600/0400.
- The current release is recorded under `DEPLOY_KIT_STATE_DIR`, or
  `<data_dir>/deploy/compose.yaml` exists as the fallback previous release.
- Ansible-deployed stack: `private-ai-kit` commands that operate on Docker should
  run on the target host (or with access to its Docker socket and paths).
- Disk space for a rendered release and a backup.

## Dry run

```bash
private-ai-kit upgrade \
  --profile single-server-production \
  --config /etc/pai/deployment.yaml \
  --dry-run
```

Dry-run validates, resolves the previous release, and prints the planned backup,
render, pull, start, health, and promote steps. It writes nothing.

## Apply

```bash
private-ai-kit upgrade ... --backup-dir /var/backups/pai --yes
```

Unless `--skip-backup` is passed, a backup is written under
`<backup-dir>/pre-upgrade-<UTC>/`. Backup failure aborts before rendering or
pulling.

Sequence on success:

1. previous release found;
2. pre-upgrade PostgreSQL dump (if applicable), config/rendered files, volume
   metadata, checksums;
3. new release rendered under `state/releases/`;
4. `docker compose ... pull`;
5. `docker compose ... up -d --wait --wait-timeout 300`;
6. health checks (`gateway`, runtime, observability, database, Redis depending on
   profile);
7. state promoted; previous release retained.

## Failure handling

| Failure | Behaviour |
|---|---|
| Pull fails | Running release is unchanged; new release remains on disk; no rollback up is attempted |
| `up` fails | Previous release is brought up with `up -d --wait --remove-orphans`; no volumes deleted |
| Health fails | Previous release is restored and health-checked; error includes backup path |
| Rollback fails | Upgrade exits with both errors and instructs manual inspection; backup is retained |
| Backup fails | Upgrade aborts before changing containers |

`--remove-orphans` on the previous release removes containers that exist only in
the failed new release. It does not remove volumes.

## Database migration compatibility

Metering and security migrations run as one-shot Compose services
(`metering-migrate`, `security-migrate`) before the application services start.
The application services wait on `service_completed_successfully`. Metering uses
the `pai` database; security uses a separate `pai_security` database created by
the rendered PostgreSQL init script on first initialization.

Risks remain:

- A new metering/security image may migrate its PostgreSQL schema forward.
- Rolling back containers does not reverse a completed schema migration.
- Restoring the pre-upgrade dump would roll back data written after the backup and
  is **not** automatic.
- The security migration uses `--no-bootstrap`; it never prints an admin key to
  logs. Create the first admin key deliberately after deployment.

If an application performed an irreversible migration, restore only after a
maintenance window and explicit confirmation. Consult the owning repository's
migration notes. Keep the pre-upgrade dump until the new version is proven.

## Explicit rollback

After a successful upgrade:

```bash
private-ai-kit rollback --config /etc/pai/deployment.yaml --dry-run
private-ai-kit rollback --config /etc/pai/deployment.yaml --yes
```

It brings up the recorded previous release, health-checks it, and updates the
state pointer. Volumes are reused. If the previous release came from
`<data_dir>/deploy` rather than a state release, the local pointer is cleared so
the fallback path is used.

## Manual rollback

If the CLI cannot run:

```bash
# List retained releases
find ~/.local/state/private-ai-kit/<name>/releases -maxdepth 1 -mindepth 1 -type d

# Bring up a specific previous release
docker compose --env-file /etc/pai/pai.env \
  -f <release>/compose.yaml up -d --wait --wait-timeout 300 --remove-orphans
```

Do not use `down --volumes`.

## Rollback validation

- `private-ai-kit health` must pass.
- Check PostgreSQL logs for failed migrations.
- Check gateway/runtime logs for version mismatch.
- Confirm data written before the upgrade is still present.
- If data or schema is inconsistent, escalate to the backup/restore procedure.

## Retired releases

The kit does not garbage-collect releases or backups. Delete only after:

- a successful upgrade has been healthy for an agreed observation period;
- a verified off-host backup exists;
- you have confirmed the release path is not the current/previous pointer.

Never delete named volumes as part of release cleanup.