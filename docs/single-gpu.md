# Single-GPU sizing

One GPU can host one vLLM or SGLang runtime and the gateway. This is the
`minimal` profile, or a production/monitored profile with one model.

## Memory budget

Approximate FP16 weights:

| Model | Weights | Minimum practical VRAM (KV cache + overhead) |
|---|---|---|
| 7B | ~14 GB | 24 GB |
| 8B | ~16 GB | 24 GB |
| 13B | ~26 GB | 40 GB |
| 32B | ~64 GB | 80 GB (H100/H200/B200 class) |
| 70B | ~140 GB | 2×80 GB tensor parallel |

Add KV-cache headroom for concurrency and `--max-model-len`. Quantized models
(AWQ/GPTQ/FP8) change these numbers; validate with the runtime and repository 05.

## Recommended configuration

```yaml
profile: minimal
gpu:
  model: NVIDIA RTX PRO 6000 Blackwell
  count: 1
model:
  source: local
  path: /var/lib/pai/models/<publisher>/<model>/<revision>
runtime:
  engine: vllm
  tensor_parallel_size: 1
  port: 8000
gateway:
  port: 8080
  public_url: https://inference.example.com
secrets:
  env_file: /etc/pai/pai.env
```

## Model load time

The Compose health check allows 300 seconds before failing. Large models on slow
local disks can take longer. If startup exceeds five minutes, the gateway
`depends_on` health condition delays gateway start; tune the healthcheck only
after confirming disk throughput. Do not disable health checks to mask load
problems.

## Known limits

- The kit does not tune GPU clocks, persistence mode, MIG, or power limits. Use
  repository 01 and vendor tooling.
- Multiple models sharing one GPU are possible with the `multi-model` profile,
  but memory contention is not managed by the kit. Prefer one model per GPU for
  production isolation.
- Tensor parallel size > 1 on a single GPU is rejected by validation.
- CPU-only inference is not supported.

## Verification

```bash
private-ai-kit health --config config.yaml
docker compose --env-file /etc/pai/pai.env -f /var/lib/pai/deploy/compose.yaml exec -T runtime \
  python3 -m vllm.entrypoints.openai.api_server --help >/dev/null
```

For model quality and throughput, use repository 05. The health checks prove
liveness, not performance.