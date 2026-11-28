# Single-server production deployment

This walkthrough deploys the `single-server-production` profile on a fresh
Ubuntu 24.04 host with one H200 and an internal DNS name.

## 1. Prepare DNS and ports

- `inference.example.com` resolves to the host.
- Ports 80/443 reachable if using Caddy; otherwise open only the gateway port to
  your reverse proxy.
- SSH (default 22) reachable from the controller.
- Outbound HTTPS allowed for image pulls and optional Hugging Face downloads.

## 2. Prepare the controller

```bash
uv venv
uv pip install -e '.[dev]'
uv tool install ansible-core
```

## 3. Configure

```bash
cp examples/single-server-production.yaml production.yaml
$EDITOR production.yaml
```

Important values:

```yaml
spec:
  target:
    host: 10.0.0.11
    ssh_user: ubuntu
  gpu:
    model: NVIDIA H200
    count: 1
  model:
    id: Qwen/Qwen2.5-14B-Instruct
    revision: main            # pin a commit for production
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-14B-Instruct/<commit>
  runtime:
    tensor_parallel_size: 1
  gateway:
    public_url: https://inference.example.com
  tls:
    enabled: true
    mode: caddy
    email: ops@example.com
  secrets:
    env_file: /etc/pai/pai.env
```

Validate and preview:

```bash
private-ai-kit validate --config production.yaml
private-ai-kit render --profile single-server-production --config production.yaml \
  --output ./rendered
private-ai-kit deploy --profile single-server-production --config production.yaml --dry-run
```

## 4. Stage the model

Download the exact revision with repository 08, or place files manually:

```bash
sudo install -d -o pai -g pai -m 0750 /var/lib/pai/models/Qwen/Qwen2.5-14B-Instruct
sudo rsync -a /source/Qwen2.5-14B-Instruct/ \
  /var/lib/pai/models/Qwen/Qwen2.5-14B-Instruct/<commit>/
sudo chown -R pai:pai /var/lib/pai/models
```

The directory is bind-mounted read-only into the runtime. Record the revision in
the config and manifest references.

## 5. Provision secrets

On the target:

```bash
sudo install -d -m 0700 -o root -g root /etc/pai/secrets
sudo install -m 0600 -o root -g root rendered/env/.env.example /etc/pai/pai.env
sudo editor /etc/pai/pai.env
```

Fill `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, and any
extra names you added. Then create the gateway keys file per repository 03:

```bash
sudo chmod 0600 /etc/pai/secrets/gateway_keys.yaml
```

The gateway keys file is mounted read-only; the kit never writes it.

## 6. Preflight

```bash
ansible-playbook -i rendered/ansible/inventory.ini rendered/ansible/playbook.yml \
  --check --diff
```

Check mode may fail on commands that cannot run read-only. Use it to inspect
package and file changes, then deploy:

```bash
private-ai-kit deploy --profile single-server-production --config production.yaml --yes
```

The inference role copies `rendered/` to `/var/lib/pai/deploy`, pulls images,
starts Compose with `--wait`, and waits for gateway health.

## 7. Verify

```bash
private-ai-kit health --config production.yaml --timeout 5
private-ai-kit health --config production.yaml --tls
```

Expected exit 0. Open SSH tunnels for Grafana and Prometheus:

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 ubuntu@10.0.0.11
```

Copy repository 04 dashboards into `rendered/grafana/dashboards/` before
render/redeploy if you want provisioned dashboards.

## 8. Verify survival

```bash
# On target
sudo reboot
# After boot
ssh ubuntu@10.0.0.11 'docker compose --env-file /etc/pai/pai.env \
  -f /var/lib/pai/deploy/compose.yaml ps'
```

Docker is enabled at boot; restart policy `unless-stopped` brings services back.
Data is in named volumes; model files are bind mounts.

## 9. Backups

Create a backup directory per run:

```bash
sudo private-ai-kit backup --config /etc/pai/deployment.yaml \
  --output /var/backups/pai/2026-11-28
```

The database dump uses `pg_dump -U pai -d pai`, rendered files are archived,
named volumes and checksums are recorded, and model files are excluded. Verify:

```bash
cd /var/backups/pai/2026-11-28
sha256sum -c checksums.sha256
```

Store backups off the host and test restores in a staging environment.

## 10. Hardening notes

- Keep Grafana, Prometheus, metering, security, and runtimes on localhost.
- Use Caddy or an external proxy; do not expose the gateway over plain HTTP.
- Enable the `security` role only after reading [`security.md`](security.md); it
  requires `pai_security_enabled=true` and `pai_confirm_security_changes=true`
  and keeps password SSH enabled unless you explicitly disable it.
- Keep the docker group small; Docker root access is host root access.
- Pin image tags and model revisions; upgrade deliberately.