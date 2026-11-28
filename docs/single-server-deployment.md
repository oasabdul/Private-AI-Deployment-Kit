# Single-server deployment

See [`deployment-single-server.md`](deployment-single-server.md) for the complete
walkthrough. This file exists as a stable entry point for the "single-server
deployment" documentation named in the repository brief.

The short version:

```bash
cp examples/single-server-production.yaml production.yaml
# edit target, model path, public URL, secrets
private-ai-kit validate --config production.yaml
private-ai-kit render --profile single-server-production --config production.yaml \
  --output ./rendered
# provision /etc/pai/pai.env and /etc/pai/secrets/gateway_keys.yaml on the target
private-ai-kit deploy --profile single-server-production --config production.yaml --yes
private-ai-kit health --config production.yaml
```

Caddy can terminate TLS when `tls.mode: caddy`; otherwise terminate TLS at an
existing proxy and keep the gateway port private. Backups, upgrades, and rollback
are documented in [`backup-recovery.md`](backup-recovery.md) and
[`upgrade-rollback.md`](upgrade-rollback.md).