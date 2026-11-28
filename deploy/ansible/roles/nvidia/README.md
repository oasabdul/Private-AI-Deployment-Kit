# nvidia

Validates that `nvidia-smi` works, installs the NVIDIA Container Toolkit from
the official repository, dearmors the signing key, and verifies that Docker's
`daemon.json` declares the `nvidia` runtime.

Driver installation is intentionally refused. Use `gpu-node-bootstrap` or a
documented manual process; installing drivers can reboot the host and break
running workloads. The role never silently installs or upgrades a driver.

Optional `pai_nvidia_validate_container=true` runs `nvidia-smi -L` in a CUDA
container. That pulls an image and is disabled by default. The role restarts
Docker only when the toolkit package changes, which can interrupt containers;
deployments run it before inference starts.

DGX Spark is arm64. The repository architecture is selected from
`ansible_facts['architecture']`; verify NVIDIA publishes the toolkit package
for the installed distribution before production use.