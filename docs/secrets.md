# Secrets

Secrets are referenced, never rendered. The kit's responsibility ends at
generating names and read-only mounts; the operator supplies values at deploy
time.

## Names in the generated env example

`env/.env.example` lists every name in the deployment plus fixed non-secret
settings:

- `PAI_LOG_LEVEL`, `PAI_LOG_FORMAT`;
- `DEPLOY_KIT_SECRETS_DIR` (path only);
- profile-derived secret names: `POSTGRES_PASSWORD`, `REDIS_PASSWORD`,
  `GRAFANA_ADMIN_PASSWORD`, `HF_TOKEN` when needed;
- any names in `spec.secrets.required`.

Secret values are empty. Placeholders such as `change-me` would be dangerous and
are not used.

## Target env file

Create `spec.secrets.env_file` on the target, for example `/etc/pai/pai.env`:

```bash
sudo install -m 0600 -o root -g root rendered/env/.env.example /etc/pai/pai.env
sudo editor /etc/pai/pai.env
```

Requirements:

- mode `0600` or `0400`; the `inference` role rejects group/other-readable files;
- never copied into the rendered bundle;
- referenced by Compose via `--env-file`;
- backed up? No, the env file is excluded from kit backups. Store it in a secrets
  manager.

Compose references look like:

```yaml
environment:
  POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
```

The rendered compose file contains the literal `${POSTGRES_PASSWORD}`. Docker
Compose resolves it only when the file is used with the env file. `docker compose
config` prints resolved values to stdout; do not log that output in production.

URLs embedded in `DATABASE_URL`/`REDIS_URL` require URL-safe passwords. Either use
a high-entropy alphanumeric password, or percent-encode reserved characters. A raw
`@`, `:`, `/`, or `?` in a password will break the URL. Redis receives its password
as a command argument; prefer an alphanumeric value and remember that Docker
inspect exposes container environment variables to privileged users.

## Gateway keys

The gateway authenticates API clients using a keys file:

- Host: `spec.secrets.secrets_dir/<spec.secrets.keys_file>` (default
  `/etc/pai/secrets/gateway_keys.yaml`).
- Container: `/etc/pai/secrets/<keys_file>` read-only.
- Format: owned by `private-inference-gateway` (repository 03). The kit does not
  generate key material, hashes, or the file schema.

Provision:

```bash
sudo install -d -m 0700 -o root -g root /etc/pai/secrets
# Write the file using repository 03's documented hashed-key format.
sudo chmod 0600 /etc/pai/secrets/gateway_keys.yaml
```

Do not store plaintext API keys. Use Argon2id hashes where the gateway supports
them, and rotate by writing a new file atomically and reloading/restarting the
gateway.

## Docker visibility limitation

Docker root access can inspect container environment variables and mounted
secrets. Any process with access to the Docker socket is effectively host root.
Mitigations:

- restrict the `docker` group;
- do not expose the Docker socket over TCP;
- use a secrets manager or short-lived credentials where possible;
- protect backups, which may contain customer data and password hashes;
- rotate secrets after host compromise.

The kit neither claims nor provides encryption at rest for Docker volumes.

## Environment interpolation defaults

`${VAR:-default}` is allowed for non-secret configuration. Defaults are rejected
for secret-like names. This prevents a committed fallback password:

```yaml
# Allowed: a non-secret path with a default.
secrets:
  env_file: ${PAI_ENV_FILE:-/etc/pai/pai.env}
```

Interpolating a secret-like name with a default is rejected:

```text
${POSTGRES_PASSWORD:-fallback}
${HF_TOKEN:-public-token}
```

Supply those values through the deployment env file or a secrets manager.

## Rotation checklist

1. Generate a new value in the secrets manager.
2. Update the backing service (PostgreSQL role, Redis requirepass, Grafana user).
3. Update the env file atomically.
4. Restart dependent containers (`docker compose up -d`).
5. Verify health and authentication.
6. Revoke the old value.
7. Record the rotation and update backups/retention policy.

## What not to do

- Do not add secrets to `spec.secrets.required` values; those are names only.
- Do not edit rendered Compose files to embed values; re-render.
- Do not email or paste env files; use a secrets manager.
- Do not include `.env` in git, even for tests.
- Do not put model tokens in model directories.