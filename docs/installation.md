# Installation

## Requirements

### Controller (rendering and orchestration)

- Python 3.11, 3.12, or 3.13.
- `uv` (recommended) or `pip`.
- Ansible core ≥ 2.15 for `private-ai-kit deploy`.
- SSH access to the target host with sudo.
- Docker CLI with Compose v2 only for local `docker compose config` validation
  and for `health`, `upgrade`, and `backup` when run on the server.

### Target host

- Ubuntu 22.04/24.04 or RHEL 9, x86_64 or arm64 (DGX Spark).
- NVIDIA GPU with a working driver and `nvidia-smi`.
- Docker Engine 25+ with the Compose v2 plugin (installed by the `docker` role if
  absent).
- systemd, SSH, sudo, and at least 32 GB RAM / 200 GB disk for the minimal
  profile; see [`profiles.md`](profiles.md).
- A read-only secret directory and an application env file provisioned by the
  operator (see [`secrets.md`](secrets.md)).

## Build component images locally

The profiles reference the collection images:

- `ghcr.io/oasabdul/private-inference-gateway:0.1.0`
- `ghcr.io/oasabdul/inference-usage-metering:0.1.0`
- `ghcr.io/oasabdul/inference-security:0.1.0`

If those tags are not published in your registry, build them locally with the
same names from sibling checkouts (clone each component repository next to this
one):

```bash
docker build -t ghcr.io/oasabdul/private-inference-gateway:0.1.0 ../private-inference-gateway
docker build -t ghcr.io/oasabdul/inference-usage-metering:0.1.0 ../inference-usage-metering
docker build -f ../inference-security/deploy/docker/Dockerfile \
  -t ghcr.io/oasabdul/inference-security:0.1.0 ../inference-security
```

If you work from the full collection workspace, `scripts/build-images.sh` at the
collection root builds all three with these tags.

The deployment kit does not pull these images during render or tests. Once the
tags exist locally, `docker compose up` uses them without a registry login.

## Install from source

```bash
cd private-ai-deployment-kit
uv venv
uv pip install -e '.[dev]'
uv run private-ai-kit version
```

Without uv:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
private-ai-kit version
```

The wheel bundles the Jinja2 templates and Ansible roles, so an installed package
can render a self-contained deployment bundle without the source checkout.

```bash
uv build
pip install dist/private_ai_deployment_kit-0.1.0-py3-none-any.whl
```

## Install Ansible (controller)

`deploy` requires `ansible-playbook` on the machine that runs the CLI:

```bash
uv tool install ansible-core
# or: pipx install ansible-core
ansible-playbook --version
```

No Galaxy collections are required; the roles use `ansible-core` builtin modules
only.

## First configuration

```bash
cp examples/minimal.yaml my-deployment.yaml
$EDITOR my-deployment.yaml
private-ai-kit validate --config my-deployment.yaml
private-ai-kit render --profile minimal --config my-deployment.yaml --output ./rendered
```

Review `rendered/README.md`. It contains the exact commands, secret paths, backup
paths, and rollback steps for that deployment.

## Provision the target

On the target host:

```bash
sudo install -d -m 0700 /etc/pai/secrets
sudo install -m 0600 /dev/null /etc/pai/pai.env   # then edit
sudo $EDITOR /etc/pai/pai.env
# Write /etc/pai/secrets/gateway_keys.yaml using repository 03's key format.
sudo chmod 0600 /etc/pai/secrets/gateway_keys.yaml
```

Set every secret name listed in `rendered/env/.env.example`. Never commit the
filled file.

## Deploy

```bash
private-ai-kit deploy --profile minimal --config my-deployment.yaml --dry-run
private-ai-kit deploy --profile minimal --config my-deployment.yaml --yes
```

`single-server-production` and `private-api` include one-shot
`metering-migrate` and `security-migrate` services. They run before the
application services and must complete successfully. The security migration
uses `--no-bootstrap` and never prints an admin key.

## Bootstrap the security admin

After the first `private-api`/security deployment, create the system tenant and
an admin key explicitly in the running security container. Replace the example
tenant/key names and store the printed key in a secrets manager immediately:

```bash
docker compose run --rm security tenant create \
  --config /etc/inference-security/config.yaml \
  --id system --name "System" --roles system_admin
docker compose run --rm security key create \
  --config /etc/inference-security/config.yaml \
  --tenant tenant_system --name bootstrap-admin \
  --models chat --scopes admin:read,admin:write
```

The exact flags are owned by repository 11; see its
[`docs/usage.md`](https://github.com/oasabdul/Inference-Security/blob/main/docs/usage.md).
Do not run `migrate` without `--no-bootstrap` in a shared Compose log stream,
because the bootstrap path prints a plaintext key once.

Or use the rendered playbook directly:

```bash
cd rendered/ansible
ansible-playbook -i inventory.ini playbook.yml --check --diff
ansible-playbook -i inventory.ini playbook.yml
```

The playbook installs Docker if needed, installs the NVIDIA Container Toolkit,
copies the bundle to `/var/lib/pai/deploy`, pulls images, starts the stack, and
waits for gateway health.

## Upgrade the controller package

```bash
uv pip install --upgrade private-ai-deployment-kit
```

Rendered bundles are versioned in their manifest. Re-render and redeploy to pick
up template changes. There is no automatic remote upgrade of the CLI itself.

## Uninstall

The Python package and its state under
`$DEPLOY_KIT_STATE_DIR` (default `~/.local/state/private-ai-kit`) can be removed
after deployments are retired. Removing the package never removes target hosts,
containers, or volumes.

## Supported Python versions

CI tests Python 3.11, 3.12, and 3.13. Python 3.10 and older are not supported
because the code uses modern type syntax and `tomllib`-era packaging behaviour.