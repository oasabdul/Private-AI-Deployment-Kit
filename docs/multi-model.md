# Multi-model deployment

The `multi-model` profile runs 2–16 runtimes and one gateway on a single host.
Each model can use vLLM or SGLang, its own image, port, and tensor-parallel size.

## Configuration

```yaml
profile: multi-model
gpu:
  count: 4
models:
  - alias: chat
    id: Qwen/Qwen2.5-7B-Instruct
    revision: main
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-7B-Instruct/main
    engine: vllm
    image: vllm/vllm-openai:v0.6.3
    port: 8000
    tensor_parallel_size: 1
  - alias: code
    id: Qwen/Qwen2.5-Coder-32B-Instruct
    revision: main
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-Coder-32B-Instruct/main
    engine: sglang
    image: lmsysorg/sglang:v0.4.2-cu124
    port: 8001
    tensor_parallel_size: 2
gateway:
  port: 8080
  public_url: https://inference.example.com
runtime:
  engine: vllm
  tensor_parallel_size: 1
```

Validation requires:

- unique aliases (explicit or derived from the model id);
- distinct host ports;
- total TP ≤ `gpu.count`;
- 2–16 models;
- explicit image tags or digests.

## Generated routing

- Services: `runtime-chat`, `runtime-code`.
- Each runtime listens on container port 8000; host ports come from `port`.
- Gateway config:

```yaml
models:
  - alias: chat
    upstream: http://runtime-chat:8000
  - alias: code
    upstream: http://runtime-code:8000
```

- Health checks address `127.0.0.1:<port>/health` and
  `127.0.0.1:<port>/v1/models`.

## GPU sharing

The kit reserves each runtime's TP device count. It does not partition GPU memory
or enforce exclusive access. Two 7B models with TP=1 on a two-GPU host is the
simple case. Several large models may all fit according to `gpu.count` but still
OOM at load. Plan memory per model and test with repository 05.

For strict isolation:

1. one model per GPU with TP=1;
2. pin devices with a custom Compose override or runtime-specific CUDA device
   variables;
3. avoid enabling `ipc: host` unnecessarily (only TP>1 sets it automatically).

## Port allocation

If `port` is omitted, the resolver assigns `runtime.port + index` in list order.
Auto-assignment still must remain unique and valid. Explicit ports are
recommended for stable health URLs and firewall rules.

## Observability

Set `observability.enabled: true` to add Prometheus and Grafana (not the exporter
set or Alertmanager). Prometheus creates one scrape job per runtime:

```text
runtime-chat:8000/metrics
runtime-code:8000/metrics
```

For GPU metrics and alerts, use the `monitored` profile instead; it currently
supports one runtime.

## Operations

```bash
private-ai-kit validate --config multi.yaml
private-ai-kit render --profile multi-model --config multi.yaml --output ./rendered
private-ai-kit deploy --profile multi-model --config multi.yaml --yes
private-ai-kit health --config multi.yaml --json
```

Upgrade renders all runtimes as one release. A failed health check rolls back the
entire release, not individual models. Startup can take longer because every
runtime must pass its health check before the gateway starts.

## Known limitations

- Gateway aliases must be unique; per-model authentication is not split by the
  kit.
- There is no per-model resource quota beyond GPU device count and Compose memory
  limits.
- Model files are read-only bind mounts; reloading a model requires a restart.
- Mixed architecture images (arm64/x86) must match the target host.
- There is no model cache eviction; size disk accordingly.