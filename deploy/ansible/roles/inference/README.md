# inference

Copies the rendered bundle to `pai_install_dir`, validates the Compose model,
optionally logs in to a registry, pulls images, runs
`docker compose up -d --wait`, and waits for gateway `/health` and `/ready`.

The deployment env file must already exist on the target with mode `0600` or
`0400`. This role never generates or copies secret values. Registry credentials
are passed through `stdin` with `no_log: true` and are not written to disk.

Idempotence: the copy task changes only when bundle content changes, pull and
converge commands report no Ansible change, and container state is converged by
Compose. It never runs `docker compose down` and never deletes volumes.