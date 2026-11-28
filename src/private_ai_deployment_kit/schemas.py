"""Pydantic schema for ``apiVersion: pai/v1`` deployment configuration.

The schema is deliberately strict: unknown keys are rejected at every level.
Profile-dependent rules that need more context (runtime mode, GPU sizing,
service ports) live in :mod:`private_ai_deployment_kit.validation`.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
MODEL_ID_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
    r"(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,127})?$"
)
REVISION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
SSH_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
RETENTION_RE = re.compile(r"^[1-9][0-9]*(?:ms|s|m|h|d|w|y)$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

Port = Annotated[int, Field(ge=1, le=65535)]
TlsMode = Literal["external", "caddy"]
Engine = Literal["vllm", "sglang"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def _absolute_path(value: str, field_name: str) -> str:
    if not value.startswith("/"):
        raise ValueError(f"{field_name} must be an absolute POSIX path")
    if "\x00" in value or "\n" in value or "\r" in value:
        raise ValueError(f"{field_name} contains a control character")
    path = PurePosixPath(value)
    if ".." in path.parts:
        raise ValueError(f"{field_name} must not contain '..' path segments")
    if str(path) == "/":
        raise ValueError(f"{field_name} must not be the filesystem root")
    return str(path)


def _image_reference(value: str) -> str:
    if not value or any(char.isspace() for char in value) or "$" in value:
        raise ValueError("image must be a literal container image reference")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*", value):
        raise ValueError("image contains characters that are not valid in an image reference")
    name, separator, digest = value.partition("@")
    if separator:
        if not DIGEST_RE.fullmatch(digest):
            raise ValueError("image digest must be sha256:<64 lowercase hex characters>")
        return value
    last_segment = name.rsplit("/", 1)[-1]
    if ":" not in last_segment:
        raise ValueError("image must include an explicit tag or digest for reproducibility")
    tag = last_segment.rsplit(":", 1)[1]
    if not TAG_RE.fullmatch(tag):
        raise ValueError("image tag is invalid")
    return value


def _http_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError as exc:  # pragma: no cover - urlsplit rarely raises
        raise ValueError("URL is malformed") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL scheme must be http or https")
    if not parsed.hostname:
        raise ValueError("URL must include a host")
    if parsed.username or parsed.password:
        raise ValueError("URLs must not embed credentials; use the secrets mechanism")
    return value.rstrip("/")


class Metadata(StrictModel):
    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError(
                "metadata.name must be a lowercase DNS-style label (1-63 characters, "
                "letters, digits, hyphens; no leading/trailing hyphen)"
            )
        return value


class Target(StrictModel):
    host: str
    ssh_user: str = "ubuntu"
    ssh_port: Port = 22

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        if not HOST_RE.fullmatch(value):
            raise ValueError("target.host must be an IPv4 address or DNS hostname")
        return value

    @field_validator("ssh_user")
    @classmethod
    def _ssh_user(cls, value: str) -> str:
        if not SSH_USER_RE.fullmatch(value):
            raise ValueError("target.ssh_user must be a valid POSIX account name")
        return value


class Gpu(StrictModel):
    model: str | None = None
    count: Annotated[int, Field(ge=0, le=16)] = 0

    @field_validator("model")
    @classmethod
    def _model(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 128:
            raise ValueError("gpu.model must be 128 characters or fewer")
        return value


class ModelSpec(StrictModel):
    alias: str | None = None
    id: str
    revision: str = "main"
    source: Literal["local", "huggingface"] = "local"
    path: str | None = None
    engine: Engine | None = None
    image: str | None = None
    port: Port | None = None
    tensor_parallel_size: Annotated[int, Field(ge=1, le=16)] | None = None

    @field_validator("alias")
    @classmethod
    def _alias(cls, value: str | None) -> str | None:
        if value is not None and not SLUG_RE.fullmatch(value):
            raise ValueError("model alias must be lowercase kebab-case")
        return value

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not MODEL_ID_RE.fullmatch(value):
            raise ValueError("model.id must look like '<publisher>/<model>' or '<model>'")
        return value

    @field_validator("revision")
    @classmethod
    def _revision(cls, value: str) -> str:
        if not REVISION_RE.fullmatch(value):
            raise ValueError("model.revision must be a branch, tag, or commit identifier")
        return value

    @field_validator("path")
    @classmethod
    def _path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _absolute_path(value, "model.path")

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        return None if value is None else _image_reference(value)

    @model_validator(mode="after")
    def _source_consistency(self) -> ModelSpec:
        if self.source == "local" and self.path is None:
            raise ValueError("model.path is required when model.source is 'local'")
        if self.source == "huggingface" and self.path is not None:
            raise ValueError("model.path must be omitted when model.source is 'huggingface'")
        return self


class RuntimeSpec(StrictModel):
    engine: Engine = "vllm"
    image: str | None = None
    port: Port = 8000
    tensor_parallel_size: Annotated[int, Field(ge=1, le=16)] = 1
    mode: Literal["included", "external"] = "included"
    upstream_url: str | None = None

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        return None if value is None else _image_reference(value)

    @field_validator("upstream_url")
    @classmethod
    def _upstream(cls, value: str | None) -> str | None:
        return None if value is None else _http_url(value)

    @model_validator(mode="after")
    def _mode_consistency(self) -> RuntimeSpec:
        if self.mode == "external" and self.upstream_url is None:
            raise ValueError("runtime.upstream_url is required when runtime.mode is 'external'")
        if self.mode == "included" and self.upstream_url is not None:
            raise ValueError("runtime.upstream_url is only valid when runtime.mode is 'external'")
        return self


class GatewaySpec(StrictModel):
    port: Port = 8080
    public_url: str = "https://inference.example.com"
    image: str | None = None

    @field_validator("public_url")
    @classmethod
    def _public_url(cls, value: str) -> str:
        return _http_url(value)

    @field_validator("image")
    @classmethod
    def _image(cls, value: str | None) -> str | None:
        return None if value is None else _image_reference(value)


class ObservabilitySpec(StrictModel):
    enabled: bool = False
    prometheus_port: Port = 9090
    grafana_port: Port = 3000
    retention: str = "15d"

    @field_validator("retention")
    @classmethod
    def _retention(cls, value: str) -> str:
        if not RETENTION_RE.fullmatch(value):
            raise ValueError("observability.retention must be a Prometheus duration such as 15d")
        return value


class TlsSpec(StrictModel):
    enabled: bool = False
    mode: TlsMode = "external"
    email: str | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not EMAIL_RE.fullmatch(value):
            raise ValueError("tls.email must be a valid email address")
        return value

    @model_validator(mode="after")
    def _caddy_requirements(self) -> TlsSpec:
        if self.mode == "caddy":
            if not self.enabled:
                raise ValueError("tls.mode 'caddy' requires tls.enabled: true")
            if self.email is None:
                raise ValueError("tls.email is required for Caddy automatic TLS")
        return self


class SecretsSpec(StrictModel):
    env_file: str
    secrets_dir: str = "/etc/pai/secrets"
    keys_file: str = "gateway_keys.yaml"
    required: Annotated[list[str], Field(max_length=64)] = Field(default_factory=list)

    @field_validator("env_file")
    @classmethod
    def _env_file(cls, value: str) -> str:
        return _absolute_path(value, "secrets.env_file")

    @field_validator("secrets_dir")
    @classmethod
    def _secrets_dir(cls, value: str) -> str:
        return _absolute_path(value, "secrets.secrets_dir")

    @field_validator("keys_file")
    @classmethod
    def _keys_file(cls, value: str) -> str:
        if not FILE_NAME_RE.fullmatch(value):
            raise ValueError("secrets.keys_file must be a plain file name, not a path")
        return value

    @field_validator("required")
    @classmethod
    def _required(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        for name in value:
            if not ENV_NAME_RE.fullmatch(name):
                raise ValueError(
                    f"secrets.required entry {name!r} must be an uppercase environment name"
                )
            if name in seen:
                raise ValueError(f"secrets.required contains duplicate name {name}")
            seen.add(name)
        return value


class Spec(StrictModel):
    target: Target
    profile: str
    gpu: Gpu = Field(default_factory=Gpu)
    model: ModelSpec | None = None
    models: Annotated[list[ModelSpec], Field(max_length=16)] | None = None
    runtime: RuntimeSpec = Field(default_factory=RuntimeSpec)
    gateway: GatewaySpec = Field(default_factory=GatewaySpec)
    data_dir: str
    secrets: SecretsSpec
    observability: ObservabilitySpec = Field(default_factory=ObservabilitySpec)
    tls: TlsSpec = Field(default_factory=TlsSpec)

    @field_validator("data_dir")
    @classmethod
    def _data_dir(cls, value: str) -> str:
        return _absolute_path(value, "spec.data_dir")

    @model_validator(mode="after")
    def _model_forms(self) -> Spec:
        if self.model is not None and self.models is not None:
            raise ValueError("spec.model and spec.models are mutually exclusive")
        if self.model is None and self.models is None:
            raise ValueError("exactly one of spec.model or spec.models must be provided")
        if self.models is not None and not self.models:
            raise ValueError("spec.models must contain at least one model")
        return self

    def model_list(self) -> list[ModelSpec]:
        if self.models is not None:
            return list(self.models)
        return [self.model] if self.model is not None else []


class DeploymentConfig(StrictModel):
    apiVersion: Literal["pai/v1"]
    kind: Literal["DeploymentConfig"]
    metadata: Metadata
    spec: Spec


DEFAULT_COMPOSE_IMAGES = {
    "gateway": "ghcr.io/oasabdul/private-inference-gateway:0.1.0",
    "metering": "ghcr.io/oasabdul/inference-usage-metering:0.1.0",
    "security": "ghcr.io/oasabdul/inference-security:0.1.0",
    "vllm": "vllm/vllm-openai:v0.6.3",
    "sglang": "lmsysorg/sglang:v0.4.2-cu124",
    "postgres": "postgres:16.4-alpine",
    "redis": "redis:7.4.1-alpine",
    "prometheus": "prom/prometheus:v2.55.1",
    "grafana": "grafana/grafana:11.3.1",
    "alertmanager": "prom/alertmanager:v0.27.0",
    "node_exporter": "prom/node-exporter:v1.8.2",
    "dcgm_exporter": "nvcr.io/nvidia/k8s/dcgm-exporter:3.3.8-3.6.0-ubuntu22.04",
    "caddy": "caddy:2.8.4",
}