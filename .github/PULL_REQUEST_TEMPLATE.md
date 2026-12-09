# Pull request

## Summary

Describe the change and the operator problem it solves. Link related issues.

## Scope

- [ ] This change is limited to the single-server deployment model documented in `docs/`.
- [ ] New or changed user-facing options are documented and tested.
- [ ] Rendered output remains deterministic and contains no secret values.
- [ ] `CHANGELOG.md` has an entry for code, CLI, schema, renderer, or test changes.
- [ ] The package version, `VERSION`, and release tag were not changed unless this is
      an explicit release pull request.

## Validation

Paste the commands you ran and their results.

```bash
uv run ruff check .
uv run mypy
uv run pytest -m "not integration and not gpu" -q
uv run private-ai-kit demo
```

Docker Compose config and Ansible syntax checks (CI runs both on Ubuntu):

```bash
for d in build/rendered/*/; do
  docker compose --env-file "$d/env/.env.example" -f "$d/compose.yaml" config -q
done

cd deploy/ansible
ANSIBLE_CONFIG=ansible.cfg ansible-playbook -i localhost, -c local \
  playbooks/site.yml --syntax-check
```

If Docker or Ansible was unavailable, say so here instead of marking the check as
passed.

## Safety review

- [ ] No plaintext secrets, tokens, passwords, or private keys in code, tests,
      examples, generated files, logs, or images.
- [ ] No privileged Compose containers were added without a documented NVIDIA
      requirement.
- [ ] Ansible `command` tasks have `changed_when`, `creates`, or `removes`.
- [ ] Upgrade/rollback paths do not delete named volumes or restore data silently.
- [ ] NVIDIA drivers are not installed or upgraded silently.
- [ ] `multi-node` remains rejected and Kubernetes/Helm remain out of scope for 0.1.x.

## Testing notes

State what is covered by unit tests and what was verified manually or remains
unverified (for example, real GPU inference, TLS issuance, or live Ansible runs).
