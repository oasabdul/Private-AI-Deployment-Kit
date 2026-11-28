"""Resolved stack plans shared by rendering, validation, and health checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from private_ai_deployment_kit.profiles import Profile
from private_ai_deployment_kit.schemas import DEFAULT_COMPOSE_IMAGES, DeploymentConfig, ModelSpec

RUNTIME_CONTAINER_PORT = 8000
GATEWAY_CONTAINER_PORT = 8080
METERING_PORT = 8081
SECURITY_PORT = 8443


def model_alias(spec: ModelSpec) -> str:
    """Return the explicit alias or a deterministic alias derived from the model id."""

    if spec.alias:
        return spec.alias
    tail = spec.id.rsplit("/", 1)[-1].lower()
    alias = re.sub(r"[^a-z0-9]+", "-", tail).strip("-")
    return alias or "model"


@dataclass(frozen=True)
class ResolvedModel:
    alias: str
    model_id: str
    revision: str
    source: Literal["local", "huggingface"]
    path: str | None
    engine: Literal["vllm", "sglang"]
    image: str
    port: int
    tensor_parallel_size: int
    service_name: str
    health_path: str = "/health"

    @property
    def upstream_url(self) -> str:
        return f"http://{self.service_name}:{RUNTIME_CONTAINER_PORT}"

    @property
    def served_model_name(self) -> str:
        return self.alias


@dataclass(frozen=True)
class StackPlan:
    profile: Profile
    include_runtime: bool
    models: tuple[ResolvedModel, ...]
    include_gateway: bool
    include_database: bool
    include_redis: bool
    include_metering: bool
    include_security: bool
    include_prometheus: bool
    include_grafana: bool
    include_alertmanager: bool
    include_node_exporter: bool
    include_dcgm_exporter: bool
    include_caddy: bool
    include_nvidia: bool
    project_name: str
    service_ports: dict[str, int] = field(default_factory=dict)

    @property
    def observability_enabled(self) -> bool:
        return self.include_prometheus or self.include_grafana

    def service_names(self) -> list[str]:
        names = [model.service_name for model in self.models]
        names.append("gateway")
        if self.include_caddy:
            names.append("caddy")
        if self.include_database:
            names.append("postgres")
        if self.include_redis:
            names.append("redis")
        if self.include_metering:
            names.extend(["metering-migrate", "metering"])
        if self.include_security:
            names.extend(["security-migrate", "security"])
        if self.include_prometheus:
            names.append("prometheus")
        if self.include_grafana:
            names.append("grafana")
        if self.include_alertmanager:
            names.append("alertmanager")
        if self.include_node_exporter:
            names.append("node-exporter")
        if self.include_dcgm_exporter:
            names.append("dcgm-exporter")
        return names

    def runtime_service_dependencies(self) -> dict[str, str]:
        return {
            model.service_name: "service_healthy" for model in self.models
        }


def resolve_models(config: DeploymentConfig, plan_profile: Profile, include_runtime: bool) -> tuple[ResolvedModel, ...]:
    """Resolve model defaults. Structural contradictions are caught by validation."""

    model_specs = config.spec.model_list()
    runtime = config.spec.runtime
    multiple = len(model_specs) > 1
    models: list[ResolvedModel] = []
    for index, spec in enumerate(model_specs):
        engine = spec.engine or runtime.engine
        if spec.image:
            image = spec.image
        elif engine == runtime.engine and runtime.image:
            image = runtime.image
        else:
            image = DEFAULT_COMPOSE_IMAGES[engine]
        port = spec.port if spec.port is not None else runtime.port + index
        tensor_parallel_size = spec.tensor_parallel_size or runtime.tensor_parallel_size
        alias = model_alias(spec)
        service_name = f"runtime-{alias}" if multiple else "runtime"
        models.append(
            ResolvedModel(
                alias=alias,
                model_id=spec.id,
                revision=spec.revision,
                source=spec.source,
                path=spec.path,
                engine=engine,
                image=image,
                port=port,
                tensor_parallel_size=tensor_parallel_size,
                service_name=service_name,
            )
        )
    return tuple(models)


def build_plan(config: DeploymentConfig, profile: Profile) -> StackPlan:
    include_runtime = profile.runtime == "required" or (
        profile.runtime == "optional" and config.spec.runtime.mode == "included"
    )
    models = resolve_models(config, profile, include_runtime) if include_runtime else ()
    if profile.observability == "required":
        observability = True
    elif profile.observability == "optional":
        observability = config.spec.observability.enabled
    else:
        observability = False

    gateway_port = config.spec.gateway.port
    ports: dict[str, int] = {"gateway": gateway_port}
    for model in models:
        ports[model.service_name] = model.port
    if profile.database:
        ports["postgres"] = 5432
    if profile.redis:
        ports["redis"] = 6379
    if profile.metering:
        ports["metering"] = METERING_PORT
    if profile.security:
        ports["security"] = SECURITY_PORT
    if observability:
        ports["prometheus"] = config.spec.observability.prometheus_port
        ports["grafana"] = config.spec.observability.grafana_port
    if profile.full_observability and observability:
        ports["alertmanager"] = 9093

    return StackPlan(
        profile=profile,
        include_runtime=include_runtime,
        models=models,
        include_gateway=True,
        include_database=profile.database,
        include_redis=profile.redis,
        include_metering=profile.metering,
        include_security=profile.security,
        include_prometheus=observability,
        include_grafana=observability,
        include_alertmanager=profile.full_observability and observability,
        include_node_exporter=profile.full_observability and observability,
        include_dcgm_exporter=profile.full_observability and observability and include_runtime,
        include_caddy=config.spec.tls.enabled and config.spec.tls.mode == "caddy",
        include_nvidia=include_runtime,
        project_name=f"pai-{config.metadata.name}",
        service_ports=ports,
    )