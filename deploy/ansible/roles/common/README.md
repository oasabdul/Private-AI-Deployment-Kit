# common

Creates the `pai` service account, data/log/backup directories, sysctl
tuning, and process limits. Installs a minimal base package set and enables
`unattended-upgrades` only on Debian-family hosts. It does not change package
update policy on RHEL silently.

Idempotent: the timezone command runs only when the current timezone differs;
the sysctl handler runs only when the managed file changes.