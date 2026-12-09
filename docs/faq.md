# Frequently asked questions

Short answers to the questions that come up most often when choosing a profile
and operating the stack. Detailed procedures are linked from each answer.

## Profiles

### Which profile should I start with?

| Situation | Start with |
|---|---|
| Evaluate one model on one GPU | `minimal` |
| One server that needs metering, PostgreSQL, Redis, and dashboards | `single-server-production` |
| Two or more models on one host | `multi-model` |
| Gateway/security control plane in front of an existing OpenAI-compatible runtime | `private-api` |
| GPU and host observability is the priority | `monitored` |
| Multiple physical hosts or a scheduler | not supported in 0.1.x; see the [roadmap](roadmap.md) |

Use `private-ai-kit profiles` for the machine-readable summary and
[profiles.md](profiles.md) for hardware envelopes and profile-specific rules.

### Why is `multi-node` rejected?

`multi-node` is a documented roadmap entry, not a profile. Version 0.1.x deploys
to one Docker host; the CLI refuses the profile with exit code 4 instead of
pretending to orchestrate multiple hosts. See
[multi-node-roadmap.md](multi-node-roadmap.md).

### Can I switch profiles later?

Yes, but a profile change is a redeployment, not a migration. Re-render with the
new profile, run `validate`, inspect `render --dry-run`, take a backup, and use
`upgrade` during a maintenance window. Different profiles add or remove services
(PostgreSQL, Redis, metering, security, observability) and change required
secrets. Named volumes are reused, but schema and data compatibility remain your
responsibility. Test the change on a non-production host first.

### Can I run the CLI on my laptop and deploy to a remote GPU host?

`profiles`, `validate`, `render`, and `demo` are local. `deploy` renders locally
and runs Ansible against the target. `health`, `status`, `upgrade`, `rollback`,
and `backup` inspect or change Docker and release state, so run them on the target
host (or with access to its Docker socket and state directory).

## Secrets

### Where do secret values live?

Only in operator-supplied files on the target:

- `spec.secrets.env_file` (required, for example `/etc/pai/pai.env`) for Compose
  variables;
- `spec.secrets.secrets_dir/<keys_file>` for gateway API-key hashes.

Rendered files contain names and `${VAR}` references, never values. The kit does
not generate credentials or fabricate env files. See [secrets.md](secrets.md).

### What are `spec.secrets.required` entries?

They are environment variable names, not values. The kit adds profile-derived
names automatically (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`,
`METERING_API_KEY`, `GRAFANA_ADMIN_PASSWORD`, and `HF_TOKEN` when a Hugging Face
model source is used). Add extra names to `required` when your runtime image or
integration needs them.

### Why does `docker compose config` print secrets?

Compose resolves `${VAR}` references and prints the result. That output is
sensitive even though the rendered file is not. Do not paste it into issues or
logs. Use `render --dry-run`, `validate`, and manifest checks for safe inspection.

### How do I rotate a secret?

Generate the new value in your secrets manager, update the backing service,
replace the env file atomically, restart dependent containers, verify health and
authentication, then revoke the old value. The full checklist is in
[secrets.md](secrets.md#rotation-checklist).

### Are env files included in backups?

No. Backups cover rendered files, PostgreSQL dumps when applicable, volume
metadata, and checksums, but deliberately exclude env files and model files.
Store env files and gateway keys in a secrets manager, and back up model
artifacts separately.

## Upgrades and rollback

### What is the difference between `deploy` and `upgrade`?

`deploy` renders and runs the generated Ansible playbook for initial host
preparation and deployment. `upgrade` is a local Docker Compose operation: it
renders a new release, takes a backup, pulls images, starts with `--wait`,
health-checks, and promotes the release. Run `upgrade` where the stack and its
state directory live, not from a workstation that cannot reach Docker.

### What does an upgrade change, and what does it leave alone?

It changes the rendered release directory, the running containers, and the local
state pointer. Named Docker volumes are reused; the project name is stable. The
kit never runs `docker compose down --volumes` and never deletes data during
upgrade or rollback. See [upgrade-rollback.md](upgrade-rollback.md).

### How does the kit decide whether to roll back?

| Failure point | Result |
|---|---|
| Backup | Aborts before rendering or pulling; the running stack is untouched |
| Image pull | Aborts; running release is unchanged |
| `compose up` or health check after containers changed | Brings the previous release back up and health-checks it |
| Rollback itself | Reports both errors, keeps the backup, and asks for manual inspection |

### Does rollback undo database migrations?

No. Metering and security migrations run as one-shot Compose services before the
application services start. A completed schema migration is not reversed by
bringing the previous containers up. Restoring the pre-upgrade PostgreSQL dump is
manual, loses writes made after the dump, and should happen only in a maintenance
window with explicit confirmation.

### Where is release state stored?

By default under `~/.local/state/private-ai-kit/<metadata.name>/`, or under
`DEPLOY_KIT_STATE_DIR` when set. The current release, previous release, retained
bundles, and backups live there (backups can also be redirected with
`--backup-dir`). Protect this directory like deployment data.

### What if `upgrade` says no previous release exists?

The stack was not deployed through this kit's recorded state, and
`<data_dir>/deploy/compose.yaml` was not found as a fallback. Run `deploy` first,
or render into the expected fallback path. `upgrade --dry-run` shows what the kit
found without changing anything.

## Health, status, and day-two operations

### Why does `status` say `unknown` while `health` passes?

`status` is read-only and derives its summary from recorded release state and
`docker compose ps`. If Docker is unavailable, the compose file is missing, or
the state directory points somewhere else, `status` reports `unknown`. `health`
probes live HTTP endpoints and databases instead. They answer different
questions; use both.

### Why does `status` not fix anything?

It is intentionally observation-only. Starting, stopping, pulling, or repairing
containers belongs to `deploy`, `upgrade`, `rollback`, or explicit Compose
commands. This keeps status safe to run during an incident.

### How do I change ports or enable TLS?

Change the configuration before rendering. Validation rejects duplicate host
ports and requires `gateway.public_url` to be HTTPS when `tls.enabled` is true.
`single-server-production` can terminate TLS with Caddy on ports 80/443; other
profiles expect an external reverse proxy. Re-render and upgrade rather than
editing generated Compose files by hand.

### Can I use external PostgreSQL or Redis?

Not in 0.1.x. The profiles deploy PostgreSQL and Redis as Compose services.
External datastores are a roadmap item; see [roadmap.md](roadmap.md).

## Development and support

### Why do the default tests not need a GPU or Docker daemon?

The default suite uses a fake command runner, local mock HTTP servers, and
rendered-output checks. Real Compose/Ansible runs are marked `integration`; real
NVIDIA hosts are marked `gpu`. CI runs the offline suite on Python 3.11–3.13 plus
an Ansible syntax check and package build. See [testing.md](testing.md).

### How do I report a bug or propose a profile?

Open a bug report or deployment profile request from the issue chooser. Never
include secrets, prompts, completions, env files, or keys. Report security issues
privately through [SECURITY.md](../SECURITY.md).
