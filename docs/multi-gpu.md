# Multi-GPU and tensor parallelism

## Rule enforced by validation

For every deployed runtime, `tensor_parallel_size` must be ≤ `gpu.count`, and the
sum of TP sizes across models must be ≤ `gpu.count`. This prevents the kit from
claiming more GPUs than the host declares.

```yaml
gpu:
  count: 4
model:
  tensor_parallel_size: 2
```

The runtime reserves two NVIDIA devices. To deploy two models with TP=2 each,
set `gpu.count: 4`.

## Configuring TP

Single-runtime profiles (`minimal`, `single-server-production`, `monitored`):

```yaml
runtime:
  tensor_parallel_size: 2
gpu:
  count: 2
```

`multi-model` allows per-model overrides:

```yaml
gpu:
  count: 4
models:
  - alias: chat
    tensor_parallel_size: 2
    port: 8000
    ...
  - alias: code
    tensor_parallel_size: 2
    port: 8001
    ...
```

When TP > 1 the runtime gets `ipc: host` and `shm_size: 16gb`. This is required by
common vLLM/SGLang tensor-parallel paths; it is not privileged mode.

## Topology prerequisites

- All selected GPUs must be visible in one container host and connected by NVLink
  or PCIe with peer access.
- NVIDIA driver and toolkit must support the runtime's CUDA version.
- GPU model mixing is not recommended; the kit does not validate NVLink topology,
  MIG, or NUMA placement.
- DGX/HGX systems need correct driver/fabric manager setup. Use repository 01.
- DGX Spark is arm64; verify the runtime image supports arm64 before deploying.

## Device allocation

Docker's device request is by count, not by UUID. The kit does not assign
specific GPU UUIDs. Concurrent runtimes may share devices depending on the
runtime and driver. For deterministic placement, use one runtime per GPU or set
`NVIDIA_VISIBLE_DEVICES` in a custom Compose override, and document the change
outside generated files.

## Verifying

On the target:

```bash
nvidia-smi
docker compose --env-file /etc/pai/pai.env -f /var/lib/pai/deploy/compose.yaml \
  exec -T runtime nvidia-smi
```

In Grafana (monitored profile), confirm DCGM metrics for every expected GPU and
check memory headroom. If a runtime OOMs during model load, reduce
`--max-model-len`, use quantization, or add GPUs; the kit does not auto-tune.

## Upgrades

Changing `gpu.count` or TP changes the Compose device reservations. Upgrade will
recreate affected containers; running requests are interrupted. Schedule a
maintenance window and take a backup first. Named volumes are preserved.