# docker

Installs Docker Engine and the Compose v2 plugin from Docker's official
repositories, enables the service, and writes `/etc/docker/daemon.json` with
JSON-file log rotation, live-restore, and a bounded default address pool.

When `pai_nvidia_runtime_enabled` is true, the daemon configuration declares
the `nvidia` runtime at `/usr/bin/nvidia-container-runtime`. The `nvidia` role
installs that binary. Docker tolerates a declared runtime whose binary is not
yet present; GPU containers cannot start until the toolkit is installed.

The Docker restart handler runs only when `daemon.json` changes. Container
images and data are not touched.