"""Static deployment profile definitions.

Profiles describe *what* is deployed and the hardware envelope. Runtime
selection and validation live in :mod:`private_ai_deployment_kit.validation`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

ObservabilityPolicy = Literal["required", "optional", "forbidden"]
RuntimePolicy = Literal["required", "optional"]

SUPPORTED_PROFILE_NAMES = (
    "minimal",
    "single-server-production",
    "multi-model",
    "private-api",
    "monitored",
)


@dataclass(frozen=True)
class Profile:
    name: str
    title: str
    summary: str
    gpu_requirement: str
    system_ram: str
    disk: str
    supported_gpus: tuple[str, ...]
    prerequisites: tuple[str, ...]
    observability: ObservabilityPolicy
    runtime: RuntimePolicy
    models_min: int
    models_max: int
    database: bool
    redis: bool
    metering: bool
    security: bool
    full_observability: bool
    tls_recommended: bool
    roadmap: bool = False

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["supported"] = not self.roadmap
        data["supported_gpus"] = list(self.supported_gpus)
        data["prerequisites"] = list(self.prerequisites)
        return data


_COMMON_GPUS = (
    "NVIDIA RTX PRO 6000 Blackwell",
    "NVIDIA H200",
    "NVIDIA B200",
    "NVIDIA DGX / HGX systems",
    "NVIDIA DGX Spark (arm64)",
    "Other CUDA 12.x-capable NVIDIA GPUs",
)

_COMMON_PREREQUISITES = (
    "Ubuntu 22.04/24.04 or RHEL 9 (x86_64 or arm64)",
    "NVIDIA driver installed and nvidia-smi working",
    "Docker Engine 25+ with the Compose v2 plugin",
    "SSH access with sudo for Ansible",
)


PROFILES: dict[str, Profile] = {
    "minimal": Profile(
        name="minimal",
        title="Minimal single-GPU inference",
        summary=(
            "One vLLM runtime serving a local model behind the private inference gateway. "
            "No database, Redis, metering, or observability stack."
        ),
        gpu_requirement="1 GPU with at least 24 GB VRAM for a 7B model at FP16",
        system_ram="32 GB",
        disk="200 GB free (model cache plus container images)",
        supported_gpus=_COMMON_GPUS,
        prerequisites=_COMMON_PREREQUISITES,
        observability="forbidden",
        runtime="required",
        models_min=1,
        models_max=1,
        database=False,
        redis=False,
        metering=False,
        security=False,
        full_observability=False,
        tls_recommended=False,
    ),
    "single-server-production": Profile(
        name="single-server-production",
        title="Production single server",
        summary=(
            "One GPU runtime, gateway, PostgreSQL, Redis, usage metering, Prometheus, "
            "and Grafana with persistent volumes and TLS guidance."
        ),
        gpu_requirement="1-2 GPUs with at least 48 GB VRAM total for 13B-32B models",
        system_ram="64 GB or more",
        disk="1 TB NVMe free (models, database, metrics, images)",
        supported_gpus=_COMMON_GPUS,
        prerequisites=(*_COMMON_PREREQUISITES, "TLS certificate or DNS name for Caddy automatic TLS"),
        observability="required",
        runtime="required",
        models_min=1,
        models_max=1,
        database=True,
        redis=True,
        metering=True,
        security=False,
        full_observability=False,
        tls_recommended=True,
    ),
    "multi-model": Profile(
        name="multi-model",
        title="Multiple models on one server",
        summary=(
            "Two or more vLLM/SGLang runtimes with distinct models and host ports, "
            "routed by one gateway. Observability is optional."
        ),
        gpu_requirement="At least 2 GPUs; total tensor-parallel size must fit available GPUs",
        system_ram="96 GB or more",
        disk="2 TB NVMe free for multiple model caches",
        supported_gpus=_COMMON_GPUS,
        prerequisites=_COMMON_PREREQUISITES,
        observability="optional",
        runtime="required",
        models_min=2,
        models_max=16,
        database=False,
        redis=False,
        metering=False,
        security=False,
        full_observability=False,
        tls_recommended=False,
    ),
    "private-api": Profile(
        name="private-api",
        title="Private API control plane",
        summary=(
            "Gateway, security service, usage metering, PostgreSQL, and Redis. The "
            "inference runtime can be included locally or supplied as an external "
            "OpenAI-compatible upstream."
        ),
        gpu_requirement=(
            "No GPU when runtime.mode=external; one or more supported GPUs when included"
        ),
        system_ram="8 GB for the control plane; add runtime requirements when included",
        disk="100 GB for the control plane; add model storage when included",
        supported_gpus=_COMMON_GPUS,
        prerequisites=_COMMON_PREREQUISITES,
        observability="forbidden",
        runtime="optional",
        models_min=1,
        models_max=1,
        database=True,
        redis=True,
        metering=True,
        security=True,
        full_observability=False,
        tls_recommended=True,
    ),
    "monitored": Profile(
        name="monitored",
        title="Inference with full observability",
        summary=(
            "One GPU runtime and gateway plus Prometheus, Grafana, Alertmanager, "
            "node-exporter, and DCGM exporter."
        ),
        gpu_requirement="1-2 GPUs with at least 24 GB VRAM",
        system_ram="64 GB or more",
        disk="1 TB NVMe free (models, metrics retention, images)",
        supported_gpus=_COMMON_GPUS,
        prerequisites=_COMMON_PREREQUISITES,
        observability="required",
        runtime="required",
        models_min=1,
        models_max=1,
        database=False,
        redis=False,
        metering=False,
        security=False,
        full_observability=True,
        tls_recommended=False,
    ),
    "multi-node": Profile(
        name="multi-node",
        title="Multi-node orchestration (roadmap)",
        summary=(
            "Roadmap only. Version 0.1.0 deploys to a single Docker host and must not "
            "be used as a multi-node orchestrator."
        ),
        gpu_requirement="Not applicable in 0.1.0",
        system_ram="Not applicable",
        disk="Not applicable",
        supported_gpus=_COMMON_GPUS,
        prerequisites=("Not implemented in 0.1.0",),
        observability="optional",
        runtime="optional",
        models_min=0,
        models_max=0,
        database=False,
        redis=False,
        metering=False,
        security=False,
        full_observability=False,
        tls_recommended=False,
        roadmap=True,
    ),
}


def get_profile(name: str) -> Profile | None:
    return PROFILES.get(name)


def supported_profiles() -> list[Profile]:
    return [PROFILES[name] for name in SUPPORTED_PROFILE_NAMES]


def all_profiles() -> list[Profile]:
    return list(PROFILES.values())