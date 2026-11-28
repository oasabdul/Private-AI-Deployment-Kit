# Security

## Threat model summary

The kit assumes:

- a trusted operator with sudo and Docker access;
- a single-tenant host (or multiple tenants separated by the gateway/security
  services, not by the kit);
- a private network or VPN for administrative access;
- NVIDIA drivers and container toolkit from trusted sources.

It does not provide physical isolation, hardware attestation, confidential
computing, or multi-host network segmentation. Software isolation is not
equivalent to physical isolation.

## Defaults

- No plaintext secrets in source, examples, rendered files, logs, or images.
- Gateway auth enabled with a read-only keys file mount.
- PostgreSQL, Redis, runtimes, Prometheus, Grafana, metering, security, and
  Alertmanager ports bound to `127.0.0.1`; only gateway or Caddy public.
- Containers not privileged; no host PID namespace except optional node-exporter.
- Docker log rotation 50 MB × 5.
- `no-new-privileges` on non-runtime control-plane services.
- Generated Ansible refuses NVIDIA driver installation and requires explicit
  confirmation for firewall/SSH changes.
- TLS verification and HTTPS URL requirement when `tls.enabled`.

## Public exposure

- Put TLS in front of the gateway. Caddy can do this automatically; otherwise use
  an external proxy and firewall the gateway.
- Restrict the gateway port to the proxy's source address.
- Keep Grafana/Prometheus on localhost and use SSH tunnels.
- Do not expose PostgreSQL, Redis, metering, security, or runtimes.
- Gateway keys must be hashed; never use plaintext bearer tokens in a file.

## Host hardening role

The `security` role is disabled by default. It requires:

```yaml
pai_security_enabled: true
pai_confirm_security_changes: true
```

It installs UFW and fail2ban on Debian hosts, allows SSH before enabling the
firewall, optionally allows the gateway port, and writes a fail2ban jail. On RHEL
it prints firewalld guidance rather than changing policy silently.

SSH changes are doubly opt-in:

```yaml
pai_ssh_hardening: true
pai_confirm_ssh_changes: true
```

The drop-in keeps `PasswordAuthentication yes` unless explicitly changed. The
handler runs `sshd -t` before reloading. Confirm key-based access before disabling
password authentication; the kit intentionally does not risk locking you out.

UFW defaults to deny incoming/allow outgoing when enabled. Review rules and
confirm the SSH port before applying. The role never opens PostgreSQL, Redis, or
monitoring ports.

## NVIDIA and Docker

- Drivers are never installed or upgraded by the kit. A bad driver update can
  break every GPU workload and require a reboot.
- The toolkit is installed from NVIDIA's official repository with a pinned GPG
  key path. The repository architecture is derived from `ansible_architecture`;
  verify arm64 support for DGX Spark.
- Docker daemon configuration includes a bounded default address pool and log
  rotation. It does not enable a remote TCP socket.
- Docker root access equals host root access. Treat membership in the `docker`
  group as privileged.

## Images and supply chain

- Every image reference must include a tag or sha256 digest.
- Tags can move; pin digests for high-assurance production if your registry
  mirror supports it.
- The kit does not scan images. Add registry scanning and signature verification
  in your platform.
- No images are pulled during tests or the demo.

## Secrets and data

- Rendered `.env.example` has empty values.
- The target env file must be mode 0600/0400 (enforced by Ansible).
- Gateway keys are mounted read-only.
- Backups exclude env/keys but may contain customer data and password hashes.
  Encrypt and restrict them.
- Prompts and completions must not be logged. The kit does not configure request
  body logging; audit the gateway/runtime logging settings.
- Docker inspect exposes container environment variables; protect the host.

## Authentication and tenancy

The kit deploys authentication services but does not implement tenant isolation
itself. `private-api` includes the security service and passes database/Redis
URLs, but repository 11 owns tenant/key semantics and policy. Verify its
configuration contract. The gateway keys file is single-gateway local auth; for
centralized key management, use the security-service mode documented by
repository 03/11.

## TLS

- Caddy automatic TLS requires a real DNS name and email; HTTP-01/TLS-ALPN
  reachability on 80/443.
- External TLS is only as good as the proxy configuration; terminate with modern
  TLS versions and HSTS at the proxy.
- `health --tls` checks certificate expiry (`warning` <30 days, `error` if
  expired). It uses system trust and hostname verification.
- TLS is transport security, not a substitute for authentication or tenant
  authorization.

## Reporting

Do not open a public issue for a vulnerability. Follow [`../SECURITY.md`](../SECURITY.md).
Include the affected version, config excerpt with secrets redacted, and a minimal
reproduction.

## Known limitations

- No image scanning, SBOM generation, or signature verification in 0.1.0.
- No automated secrets-manager integration; operators supply files or env.
- No host firewall automation on RHEL (guidance only).
- No FIPS or confidential-computing mode.
- DCGM exporter requires `SYS_ADMIN` capability and may need extra NVIDIA setup.
- Gateway/service image behaviour is owned by the other repositories; this kit
  configures and deploys them but cannot guarantee their internal security.