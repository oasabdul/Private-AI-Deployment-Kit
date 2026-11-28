# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | Yes |
| < 0.1 | No |

This project is pre-1.0. Security fixes land on the latest 0.1.x release; no
backports to older minors are promised.

## Reporting a vulnerability

Do not open a public issue. Use GitHub's private security advisory flow for
`oasabdul/private-ai-deployment-kit` when the repository is published, or the
private contact method provided by the maintainer.

Include:

- affected version and profile;
- a secrets-redacted configuration excerpt;
- steps to reproduce;
- impact (credential exposure, host compromise, cross-tenant access, etc.);
- whether Docker, Ansible, or a third-party image is involved;
- any suggested fix.

Do not send real API keys, env files, model prompts, or customer data. If a secret
was exposed, rotate it before reporting.

## Scope

In scope:

- config validation bypasses that render secret values or unsafe Compose;
- path traversal in rendered or backup paths;
- secret leakage in logs, manifests, errors, backups, or rendered files;
- command injection through configuration values;
- Ansible tasks that install untrusted content, expose credentials, or lock out
  SSH silently;
- upgrade/rollback logic that deletes volumes or leaves a broken state without
  reporting;
- health-check TLS verification weaknesses;
- privilege escalation in the CLI or generated artifacts.

Out of scope for this repository (report to the owning repository):

- gateway authentication/routing internals (repository 03);
- metering correctness (07);
- security-service tenant policy (11);
- runtime image vulnerabilities (vLLM/SGLang/NVIDIA);
- observability image vulnerabilities;
- NVIDIA driver vulnerabilities.

Also out of scope: issues that require a compromised host, Docker root access, or
physical access, unless the kit makes the impact materially worse.

## Response

Maintainers will acknowledge reports as capacity permits, validate impact, and
coordinate a fix and disclosure. This is a community project without a paid
incident-response commitment.

## Security limitations

- Docker root access is host root access. Container environment variables and
  mounted secrets are visible to anyone with Docker access.
- The kit does not scan images, verify signatures, or generate SBOMs.
- No secrets-manager integration in 0.1.0; operators supply env files and keys.
- Host hardening is optional and conservative; RHEL firewall changes are manual.
- Software isolation is not physical isolation.
- TLS protects transport, not tenant authorization.
- Backups exclude env/keys but may contain customer data and password hashes.

See [`docs/security.md`](docs/security.md) for the full model.