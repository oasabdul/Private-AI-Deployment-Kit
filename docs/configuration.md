# Configuration reference

Configuration is YAML with `apiVersion: pai/v1`, `kind: DeploymentConfig`.
Unknown keys are rejected at every level. Every config has a Pydantic schema and
is checked by `private-ai-kit validate`.

## Precedence and interpolation

Precedence: CLI flag > environment variable > configuration file > built-in
default.

- `--config` > `PAI_CONFIG_FILE`.
- `--profile` > `DEPLOY_KIT_PROFILE` > `spec.profile`.
- `--timeout`, `--output`, and operation flags only come from the CLI.

`${VAR}` and `${VAR:-default}` interpolation is applied to the raw YAML text
before parsing. Missing variables without a default are errors. Secret-like
names (`*_PASSWORD`, `*_SECRET`, `*_TOKEN`, `*_API_KEY`, `*_PRIVATE_KEY`,
`*_ACCESS_KEY`, `*_CREDENTIALS`) cannot have defaults. This prevents a committed
fallback credential.

```yaml
target:
  host: ${PAI_TARGET_HOST:-10.0.0.11}
```

`${VAR}` is not a secret value mechanism inside rendered Compose. Compose
references such as `${POSTGRES_PASSWORD}` are passed through literally and
resolved by Docker Compose from `--env-file` at deploy time.

## Top-level

```yaml
apiVersion: pai/v1
kind: DeploymentConfig
metadata:
  name: gpu-01
spec: {}
```

`metadata.name` is a lowercase DNS label (1–63 characters). It becomes the
Compose project prefix (`pai-gpu-01`) and the state directory name.

## `spec.target`

| Field | Type | Default | Rules |
|---|---|---|---|
| `host` | string | required | IPv4 address or DNS hostname; no scheme, spaces, or IPv6 literal |
| `ssh_user` | string | `ubuntu` | POSIX account name |
| `ssh_port` | integer | `22` | 1–65535 |

The generated inventory uses `StrictHostKeyChecking=accept-new`. Verify the host
fingerprint out of band for production.

## `spec.profile`

One of `minimal`, `single-server-production`, `multi-model`, `private-api`,
`monitored`. `multi-node` is parsed only to produce an explicit unsupported
error (exit 4). See [`profiles.md`](profiles.md).

## `spec.gpu`

| Field | Type | Default | Rules |
|---|---|---|---|
| `model` | string | null | required when a local runtime is deployed; max 128 characters |
| `count` | integer | `0` | 0–16; ≥1 and model required for local runtimes; sum of tensor-parallel sizes must fit |

The model string is descriptive; any CUDA 12.x-capable NVIDIA GPU is accepted.
The kit validates capacity and reserves devices, not vendor model names. For
`private-api` with `runtime.mode: external`, count may be zero and GPU settings
are ignored with a warning.

## `spec.model` and `spec.models`

Exactly one of `model` (single object) or `models` (list) is required.

| Field | Type | Default | Rules |
|---|---|---|---|
| `alias` | string | derived | lowercase kebab-case; unique after derivation; used as runtime service name and gateway alias |
| `id` | string | required | `<publisher>/<model>` or `<model>` |
| `revision` | string | `main` | branch, tag, or commit identifier |
| `source` | enum | `local` | `local` or `huggingface` |
| `path` | absolute path | null | required for `local`, forbidden for `huggingface`; no `..` |
| `engine` | enum | inherits `runtime.engine` | `vllm` or `sglang` |
| `image` | string | engine default | explicit tag or sha256 digest |
| `port` | integer | `runtime.port + index` | distinct published host port |
| `tensor_parallel_size` | integer | inherits runtime | 1–16 |

For local sources the path is bind-mounted read-only at `/models/model`. For
Hugging Face sources the container receives `HF_TOKEN` by reference and a named
Hugging Face cache volume.

Example multi-model:

```yaml
models:
  - alias: chat
    id: Qwen/Qwen2.5-7B-Instruct
    revision: main
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-7B-Instruct/main
    port: 8000
    engine: vllm
  - alias: code
    id: Qwen/Qwen2.5-Coder-7B-Instruct
    revision: main
    source: local
    path: /var/lib/pai/models/Qwen/Qwen2.5-Coder-7B-Instruct/main
    port: 8001
    engine: sglang
```

## `spec.runtime`

| Field | Type | Default | Rules |
|---|---|---|---|
| `engine` | enum | `vllm` | `vllm` or `sglang` |
| `image` | string | engine default | explicit tag or digest; forbidden in external mode |
| `port` | integer | `8000` | 1–65535; base port for models |
| `tensor_parallel_size` | integer | `1` | 1–16 |
| `mode` | enum | `included` | `included` or `external` |
| `upstream_url` | URL | null | required and only valid in external mode |

`external` is supported only by `private-api`; all other profiles require a
locally deployed runtime. External URLs must be http(s), contain a host, and not
embed credentials.

Default images: `vllm/vllm-openai:v0.6.3`,
`lmsysorg/sglang:v0.4.2-cu124`.

## `spec.gateway`

| Field | Type | Default | Rules |
|---|---|---|---|
| `port` | integer | `8080` | unique published host port |
| `public_url` | URL | `https://inference.example.com` | http(s), no credentials; https required when TLS is enabled |
| `image` | string | `ghcr.io/oasabdul/private-inference-gateway:0.1.0` | explicit tag or digest |

The gateway config is generated from `INTEGRATION.md`: listen on
`0.0.0.0:8080`, models with upstream URLs, auth enabled with a keys file, metrics
enabled, and optional metering/security URLs.

## `spec.data_dir`

Absolute path, default none. Used for generated persistent data, the Ansible
install directory (`<data_dir>/deploy`), and the health fallback compose path. It
must not be `/` or contain `..`.

## `spec.secrets`

| Field | Type | Default | Rules |
|---|---|---|---|
| `env_file` | absolute path | required | e.g. `/etc/pai/pai.env`; mode 0600/0400 on target |
| `secrets_dir` | absolute path | `/etc/pai/secrets` | mounted read-only at `/etc/pai/secrets` |
| `keys_file` | file name | `gateway_keys.yaml` | plain file name, no path separators |
| `required` | list of env names | `[]` | uppercase names, unique; names only, never values |

The kit adds implicit required names from the profile: `POSTGRES_PASSWORD`,
`REDIS_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, and `HF_TOKEN` when a model source is
`huggingface`. These appear as empty entries in `env/.env.example`.

The gateway keys file path becomes
`/etc/pai/secrets/<keys_file>` inside the container. The file format is owned by
`private-inference-gateway`; the kit only mounts it.

## `spec.observability`

| Field | Type | Default | Rules |
|---|---|---|---|
| `enabled` | boolean | `false` | required for production/monitored, forbidden for minimal/private-api |
| `prometheus_port` | integer | `9090` | bound to 127.0.0.1 |
| `grafana_port` | integer | `3000` | bound to 127.0.0.1 |
| `retention` | duration | `15d` | `[1-9][0-9]*(ms|s|m|h|d|w|y)` |

`multi-model` accepts observability either way. Prometheus scrapes gateway and
runtimes, plus metering/security when present, exporters in `monitored`.
Grafana provisioning references dashboards from repository 04; none are
duplicated.

## `spec.tls`

| Field | Type | Default | Rules |
|---|---|---|---|
| `enabled` | boolean | `false` | when true, `gateway.public_url` must be https |
| `mode` | enum | `external` | `external` or `caddy` |
| `email` | string | null | required for Caddy automatic TLS; no credentials in URLs |

With `mode: caddy`, a Caddy service publishes 80/443, terminates TLS, and
proxies to `gateway:8080`. The gateway is then published only on
`127.0.0.1:<gateway.port>` for local health checks. With `mode: external`, no
proxy is deployed; restrict the gateway port at the firewall to your proxy.

## Validation matrix

Checked rules include:

- schema and unknown keys at every level;
- API version, kind, metadata name;
- absolute paths, no `..`, no control characters;
- model ID, revision, alias derivation and uniqueness;
- image references with explicit tag or digest;
- SSH host/user/port, gateway/runtime/observability ports;
- duplicate published host ports across gateway, runtimes, metering, security,
  Prometheus, Grafana, Alertmanager, and Caddy 80/443;
- GPU count and total tensor-parallel size;
- profile compatibility for runtime mode, model count, and observability;
- Caddy email and TLS HTTPS consistency;
- secret names, duplicates, and defaults;
- local model path required, Hugging Face path forbidden;
- external runtime URL and single-model mapping;
- gateway port conflicts with Caddy 80/443.

Exit code `3` indicates a configuration error; `4` indicates an unsupported
profile/environment.