"""Semantic validation and canonical hashing for deployment configuration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from private_ai_deployment_kit.errors import ConfigError, UnsupportedError
from private_ai_deployment_kit.profiles import PROFILES, SUPPORTED_PROFILE_NAMES, Profile
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.stack import (
    METERING_PORT,
    SECURITY_PORT,
    StackPlan,
    build_plan,
    model_alias,
)


@dataclass(frozen=True)
class ValidatedDeployment:
    config: DeploymentConfig
    profile: Profile
    plan: StackPlan
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def config_sha256(self) -> str:
        return config_sha256(self.config)

    @property
    def secret_names(self) -> tuple[str, ...]:
        return effective_secret_names(self.config, self.plan)


def canonical_config_json(config: DeploymentConfig) -> str:
    return json.dumps(
        config.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def config_sha256(config: DeploymentConfig) -> str:
    return hashlib.sha256(canonical_config_json(config).encode("utf-8")).hexdigest()


def effective_secret_names(config: DeploymentConfig, plan: StackPlan) -> tuple[str, ...]:
    names = set(config.spec.secrets.required)
    if plan.include_database:
        names.add("POSTGRES_PASSWORD")
    if plan.include_redis:
        names.add("REDIS_PASSWORD")
    if plan.include_metering:
        names.add("METERING_API_KEY")
    if plan.include_grafana:
        names.add("GRAFANA_ADMIN_PASSWORD")
    if any(model.source == "huggingface" for model in plan.models):
        names.add("HF_TOKEN")
    return tuple(sorted(names))


def _profile_for(name: str | None, config: DeploymentConfig) -> Profile:
    profile_name = name or config.spec.profile
    if profile_name not in PROFILES:
        supported = ", ".join(SUPPORTED_PROFILE_NAMES)
        raise UnsupportedError(
            f"unsupported profile {profile_name!r}; supported profiles: {supported}"
        )
    profile = PROFILES[profile_name]
    if profile.roadmap:
        raise UnsupportedError(
            f"profile {profile_name!r} is documented roadmap only and is not deployable in 0.1.0"
        )
    return profile


def validate_deployment(
    config: DeploymentConfig,
    profile_name: str | None = None,
) -> ValidatedDeployment:
    """Validate profile compatibility and return a resolved deployment.

    Profile incompatibilities raise :class:`UnsupportedError` (exit 4).
    Invalid values raise :class:`ConfigError` (exit 3) with every problem listed.
    """

    profile = _profile_for(profile_name, config)
    problems: list[str] = []
    unsupported: list[str] = []
    warnings: list[str] = []

    spec = config.spec
    model_specs = spec.model_list()
    alias_list = [model_alias(model) for model in model_specs]

    if len(set(alias_list)) != len(alias_list):
        duplicate_aliases = sorted({alias for alias in alias_list if alias_list.count(alias) > 1})
        problems.append(f"model aliases must be unique; duplicates: {', '.join(duplicate_aliases)}")

    if profile.runtime == "required" and spec.runtime.mode == "external":
        unsupported.append(
            f"profile {profile.name!r} requires a locally deployed runtime; "
            "runtime.mode 'external' is only supported by the 'private-api' profile"
        )
    if spec.runtime.mode == "external" and profile.name != "private-api":
        unsupported.append(
            "runtime.mode 'external' is only supported by the 'private-api' profile"
        )
    if spec.runtime.mode == "external" and len(model_specs) != 1:
        problems.append("external runtime mode supports exactly one model mapping")

    if not (profile.models_min <= len(model_specs) <= profile.models_max):
        unsupported.append(
            f"profile {profile.name!r} accepts between {profile.models_min} and "
            f"{profile.models_max} models; received {len(model_specs)}"
        )

    if profile.observability == "required" and not spec.observability.enabled:
        unsupported.append(
            f"profile {profile.name!r} requires observability.enabled: true"
        )
    if profile.observability == "forbidden" and spec.observability.enabled:
        unsupported.append(
            f"profile {profile.name!r} does not include observability; "
            "set observability.enabled: false"
        )

    include_runtime = profile.runtime == "required" or (
        profile.runtime == "optional" and spec.runtime.mode == "included"
    )

    if include_runtime:
        if spec.gpu.count < 1:
            problems.append(
                f"profile {profile.name!r} deploys a local runtime and requires gpu.count >= 1"
            )
        if not spec.gpu.model:
            problems.append(
                f"profile {profile.name!r} deploys a local runtime and requires gpu.model"
            )
        if profile.name == "minimal" and any(m.source != "local" for m in model_specs):
            unsupported.append(
                "profile 'minimal' requires local model paths; use a profile with a "
                "model cache for huggingface sources"
            )

    try:
        plan = build_plan(config, profile)
    except (ValueError, OverflowError) as exc:
        problems.append(f"could not resolve stack: {exc}")
        return ValidatedDeployment(config=config, profile=profile, plan=_empty_plan(profile))

    if include_runtime and spec.gpu.count >= 1:
        total_tp = 0
        for model in plan.models:
            if model.tensor_parallel_size > spec.gpu.count:
                problems.append(
                    f"model {model.alias!r} requests tensor_parallel_size="
                    f"{model.tensor_parallel_size}, larger than gpu.count={spec.gpu.count}"
                )
            total_tp += model.tensor_parallel_size
        if total_tp > spec.gpu.count:
            problems.append(
                f"total tensor-parallel size {total_tp} exceeds gpu.count={spec.gpu.count}; "
                "reduce tensor_parallel_size or add GPUs"
            )

    if spec.runtime.mode == "external" and spec.gpu.count > 0:
        warnings.append("gpu settings are ignored when runtime.mode is 'external'")
    if spec.runtime.mode == "external" and profile.name == "private-api":
        warnings.append(
            "the external runtime is not managed by this kit; its availability is checked "
            "through the gateway only"
        )

    resolved_ports = [model.port for model in plan.models]
    for port in resolved_ports:
        if not 1 <= port <= 65535:
            problems.append(f"resolved runtime port {port} is outside 1-65535")
    if len(set(resolved_ports)) != len(resolved_ports):
        problems.append("each runtime must use a distinct host port; check model.port values")

    published: dict[int, list[str]] = {}

    def add_port(port: int, label: str) -> None:
        published.setdefault(port, []).append(label)

    add_port(spec.gateway.port, "gateway")
    for model in plan.models:
        add_port(model.port, model.service_name)
    if plan.include_metering:
        add_port(METERING_PORT, "metering")
    if plan.include_security:
        add_port(SECURITY_PORT, "security")
    if plan.include_prometheus:
        add_port(spec.observability.prometheus_port, "prometheus")
    if plan.include_grafana:
        add_port(spec.observability.grafana_port, "grafana")
    if plan.include_alertmanager:
        add_port(9093, "alertmanager")
    if plan.include_caddy:
        add_port(80, "caddy-http")
        add_port(443, "caddy-https")

    for port, labels in sorted(published.items()):
        if len(labels) > 1:
            problems.append(
                f"host port {port} is assigned to multiple services: {', '.join(labels)}"
            )

    if spec.tls.enabled and not spec.gateway.public_url.startswith("https://"):
        problems.append("gateway.public_url must use https when tls.enabled is true")
    if plan.include_caddy and spec.gateway.port in {80, 443}:
        problems.append(
            "gateway.port must not be 80 or 443 when Caddy terminates TLS on this host"
        )

    if spec.runtime.image is not None and spec.runtime.mode == "external":
        problems.append("runtime.image is only valid when runtime.mode is 'included'")

    if problems:
        raise ConfigError("deployment configuration is invalid", details=problems)
    if unsupported:
        raise UnsupportedError(unsupported[0], details=unsupported[1:])

    return ValidatedDeployment(
        config=config,
        profile=profile,
        plan=plan,
        warnings=tuple(warnings),
    )


def _empty_plan(profile: Profile) -> StackPlan:
    return StackPlan(
        profile=profile,
        include_runtime=False,
        models=(),
        include_gateway=True,
        include_database=profile.database,
        include_redis=profile.redis,
        include_metering=profile.metering,
        include_security=profile.security,
        include_prometheus=False,
        include_grafana=False,
        include_alertmanager=False,
        include_node_exporter=False,
        include_dcgm_exporter=False,
        include_caddy=False,
        include_nvidia=False,
        project_name="pai-invalid",
    )