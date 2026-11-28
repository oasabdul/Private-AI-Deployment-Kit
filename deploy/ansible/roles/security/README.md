# security

Disabled by default. Enabling requires **two** explicit variables:
`pai_security_enabled=true` and `pai_confirm_security_changes=true`.

On Debian-family hosts it installs UFW and fail2ban, allows SSH **before**
enabling the firewall, optionally allows the gateway port, and writes a
fail2ban jail for sshd. On RHEL it prints firewalld guidance and does not
change firewall policy automatically.

SSH hardening is a separate opt-in (`pai_ssh_hardening=true` plus
`pai_confirm_ssh_changes=true`). The drop-in keeps `PasswordAuthentication yes`
by default to avoid lockout; only set it to `no` after verifying key access.
The handler validates `sshd -t` before reloading sshd, so an invalid file is
not loaded by a running daemon.

This role is host hardening guidance, not a substitute for tenant isolation,
network segmentation, or a secrets manager.