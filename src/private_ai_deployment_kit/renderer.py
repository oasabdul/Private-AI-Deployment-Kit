"""Deterministic rendering of deployment bundles and manifests."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from private_ai_deployment_kit import __version__
from private_ai_deployment_kit.compose import build_compose
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.observability import (
    build_alert_rules,
    build_alertmanager_config,
    build_gateway_config,
    build_prometheus_config,
)
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.secrets import env_example_entries
from private_ai_deployment_kit.stack import StackPlan
from private_ai_deployment_kit.validation import ValidatedDeployment

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
MANIFEST_KIND = "DeploymentManifest"
MANIFEST_API_VERSION = "pai/v1"


def _to_yaml(value: Any) -> str:
    return yaml.safe_dump(
        value,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=1000,
    ).rstrip("\n")


def _jinja_environment() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        undefined=StrictUndefined,
        autoescape=select_autoescape(default=False),
        keep_trailing_newline=True,
        trim_blocks=False,
        lstrip_blocks=False,
    )
    environment.filters["toyaml"] = _to_yaml
    return environment


def _render(template: str, **context: Any) -> str:
    return _jinja_environment().get_template(template).render(**context)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _generated_at() -> tuple[str, int | None]:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is None:
        timestamp = datetime.now(UTC).replace(microsecond=0)
        return timestamp.isoformat().replace("+00:00", "Z"), None
    try:
        value = int(epoch)
    except ValueError as exc:
        raise OperationError(
            f"SOURCE_DATE_EPOCH must be an integer, got {epoch!r}"
        ) from exc
    try:
        timestamp = datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise OperationError(f"SOURCE_DATE_EPOCH is out of range: {epoch}") from exc
    return timestamp.replace(microsecond=0).isoformat().replace("+00:00", "Z"), value


def _role_source_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parent / "ansible" / "roles",
        Path(__file__).resolve().parents[2] / "deploy" / "ansible" / "roles",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise OperationError(
        "Ansible role source directory not found",
        details=[
            "expected packaged roles at private_ai_deployment_kit/ansible/roles "
            "or deploy/ansible/roles in the source tree"
        ],
    )


def _service_rows(config: DeploymentConfig, plan: StackPlan) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for model in plan.models:
        rows.append(
            {
                "name": model.service_name,
                "role": f"Inference runtime ({model.engine}, {model.alias})",
                "port": f"127.0.0.1:{model.port}",
            }
        )
    gateway_bound = "127.0.0.1" if plan.include_caddy else "0.0.0.0"
    rows.append(
        {
            "name": "gateway",
            "role": "OpenAI-compatible private gateway",
            "port": f"{gateway_bound}:{config.spec.gateway.port}",
        }
    )
    if plan.include_caddy:
        rows.append({"name": "caddy", "role": "TLS reverse proxy", "port": "0.0.0.0:80, 0.0.0.0:443"})
    if plan.include_database:
        rows.append({"name": "postgres", "role": "PostgreSQL", "port": "internal only"})
    if plan.include_redis:
        rows.append({"name": "redis", "role": "Redis", "port": "internal only"})
    if plan.include_metering:
        rows.append(
            {"name": "metering", "role": "Usage metering", "port": "127.0.0.1:8081"}
        )
    if plan.include_security:
        rows.append(
            {"name": "security", "role": "Tenant and key security", "port": "127.0.0.1:8443"}
        )
    if plan.include_prometheus:
        rows.append(
            {
                "name": "prometheus",
                "role": "Metrics and alert rules",
                "port": f"127.0.0.1:{config.spec.observability.prometheus_port}",
            }
        )
    if plan.include_grafana:
        rows.append(
            {
                "name": "grafana",
                "role": "Dashboards",
                "port": f"127.0.0.1:{config.spec.observability.grafana_port}",
            }
        )
    if plan.include_alertmanager:
        rows.append(
            {"name": "alertmanager", "role": "Alert routing", "port": "127.0.0.1:9093"}
        )
    if plan.include_node_exporter:
        rows.append(
            {"name": "node-exporter", "role": "Host metrics", "port": "internal only"}
        )
    if plan.include_dcgm_exporter:
        rows.append(
            {"name": "dcgm-exporter", "role": "GPU metrics", "port": "internal only"}
        )
    return rows


def _public_host(config: DeploymentConfig) -> str:
    return urlsplit(config.spec.gateway.public_url).hostname or "inference.example.com"


def _base_context(deployment: ValidatedDeployment) -> dict[str, Any]:
    return {
        "kit_version": __version__,
        "config": deployment.config,
        "profile": deployment.profile,
        "plan": deployment.plan,
        "deployment": deployment,
        "target": deployment.config.spec.target,
    }


def _template_files(deployment: ValidatedDeployment, generated_at: str) -> dict[str, str]:
    config = deployment.config
    plan = deployment.plan
    context = _base_context(deployment)
    compose = build_compose(config, plan)

    files: dict[str, str] = {}
    files["compose.yaml"] = _render("compose.yaml.j2", compose=compose, **context)
    files["env/.env.example"] = _render(
        "env.example.j2",
        env_entries=env_example_entries(deployment),
        **context,
    )
    files["gateway/config.yaml"] = _render(
        "gateway-config.yaml.j2",
        gateway_config=build_gateway_config(config, plan),
        **context,
    )
    if plan.include_security:
        files["postgres/init.sql"] = (
            "CREATE DATABASE pai_security OWNER pai;\n"
            "GRANT ALL PRIVILEGES ON DATABASE pai_security TO pai;\n"
        )
    if plan.include_prometheus:
        files["prometheus/prometheus.yml"] = _render(
            "prometheus/prometheus.yml.j2",
            prometheus_config=build_prometheus_config(config, plan),
            **context,
        )
        files["prometheus/alerts.yml"] = _render(
            "prometheus/alerts.yml.j2",
            alert_rules=build_alert_rules(plan),
            **context,
        )
    if plan.include_alertmanager:
        files["prometheus/alertmanager.yml"] = _render(
            "prometheus/alertmanager.yml.j2",
            alertmanager_config=build_alertmanager_config(),
            **context,
        )
    if plan.include_grafana:
        files["grafana/provisioning/datasources/datasources.yaml"] = _render(
            "grafana/datasources.yml.j2", **context
        )
        files["grafana/provisioning/dashboards/dashboards.yaml"] = _render(
            "grafana/dashboards.yml.j2", **context
        )
        files["grafana/dashboards/README.md"] = _render(
            "grafana/dashboards-readme.md.j2", **context
        )
    if plan.include_caddy:
        files["caddy/Caddyfile"] = _render(
            "caddy/Caddyfile.j2",
            public_host=_public_host(config),
            **context,
        )

    files["ansible/inventory.ini"] = _render(
        "ansible/inventory.ini.j2", **context
    )
    files["ansible/ansible.cfg"] = _render("ansible/ansible.cfg.j2", **context)
    files["ansible/playbook.yml"] = _render(
        "ansible/playbook.yml.j2",
        **context,
    )
    files["README.md"] = _render(
        "rendered-README.md.j2",
        generated_at=generated_at,
        public_host=_public_host(config),
        service_rows=_service_rows(config, plan),
        volume_names=[f"{plan.project_name}_{name}" for name in sorted(compose["volumes"])],
        **context,
    )
    return files


def _copy_roles(files: dict[str, bytes]) -> None:
    roles_root = _role_source_dir()
    for path in sorted(roles_root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(roles_root)
        destination = Path("ansible/roles") / relative
        files[destination.as_posix()] = path.read_bytes()


@dataclass(frozen=True)
class RenderedBundle:
    deployment: ValidatedDeployment
    files: dict[str, bytes]
    manifest: dict[str, Any]
    generated_at: str

    @property
    def manifest_bytes(self) -> bytes:
        return (json.dumps(self.manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")

    @property
    def manifest_sha256(self) -> str:
        return str(self.manifest["manifest_sha256"])

    def summary(self, output: Path | None = None, *, dry_run: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "dry_run": dry_run,
            "profile": self.deployment.profile.name,
            "config": self.deployment.config.metadata.name,
            "config_sha256": self.deployment.config_sha256,
            "manifest_sha256": self.manifest_sha256,
            "generated_at": self.generated_at,
            "file_count": len(self.files),
            "warnings": list(self.deployment.warnings),
        }
        if output is not None:
            result["output"] = str(output)
        return result


def build_bundle(deployment: ValidatedDeployment) -> RenderedBundle:
    generated_at, epoch = _generated_at()
    compose = build_compose(deployment.config, deployment.plan)
    text_files = _template_files(deployment, generated_at)
    files: dict[str, bytes] = {
        relative: content.encode("utf-8") if isinstance(content, str) else content
        for relative, content in text_files.items()
    }
    _copy_roles(files)

    file_entries = {
        relative: {"sha256": _sha256(content), "size": len(content)}
        for relative, content in sorted(files.items())
    }
    manifest: dict[str, Any] = {
        "apiVersion": MANIFEST_API_VERSION,
        "kind": MANIFEST_KIND,
        "kit_version": __version__,
        "profile": deployment.profile.name,
        "config_name": deployment.config.metadata.name,
        "config_sha256": deployment.config_sha256,
        "project_name": deployment.plan.project_name,
        "generated_at": generated_at,
        "source_date_epoch": epoch,
        "versions": {
            "kit": __version__,
            "config_api": deployment.config.apiVersion,
            "compose_spec": "v2",
        },
        "images": {
            service: service_config["image"]
            for service, service_config in sorted(compose["services"].items())
            if "image" in service_config
        },
        "files": file_entries,
        "warnings": list(deployment.warnings),
    }
    manifest_without_hash = dict(manifest)
    canonical = json.dumps(
        manifest_without_hash,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    manifest["manifest_sha256"] = _sha256(canonical)

    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    return RenderedBundle(
        deployment=deployment,
        files=dict(sorted(files.items())),
        manifest=manifest,
        generated_at=generated_at,
    )


def _safe_relative(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise OperationError(f"refusing unsafe rendered path: {path}")
    return candidate


def _load_owned_manifest(output: Path) -> dict[str, Any] | None:
    manifest_path = output / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OperationError(
            f"output directory contains an unreadable manifest.json: {exc}"
        ) from exc
    if not isinstance(data, dict) or data.get("kind") != MANIFEST_KIND:
        raise OperationError(
            f"{output} contains manifest.json but it is not a {MANIFEST_KIND}"
        )
    return data


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def write_bundle(bundle: RenderedBundle, output: Path | str) -> Path:
    destination = Path(output).expanduser()
    if destination.exists() and not destination.is_dir():
        raise OperationError(f"render output is not a directory: {destination}")

    old_manifest = None
    if destination.exists():
        entries = list(destination.iterdir())
        if entries:
            old_manifest = _load_owned_manifest(destination)
            if old_manifest is None:
                raise OperationError(
                    f"refusing to overwrite non-empty unmanaged directory: {destination}",
                    details=[
                        "choose an empty directory or a directory previously rendered by this kit"
                    ],
                )
    destination.mkdir(parents=True, exist_ok=True)

    old_files: set[str] = set()
    if old_manifest is not None:
        old_files = set(old_manifest.get("files", {}))

    manifest_content = bundle.files["manifest.json"]
    for relative, content in bundle.files.items():
        if relative == "manifest.json":
            continue
        _atomic_write(destination / _safe_relative(relative), content)
    # The manifest is the ownership marker and is written only after every file.
    _atomic_write(destination / "manifest.json", manifest_content)

    for stale in sorted(old_files - set(bundle.files)):
        stale_path = destination / _safe_relative(stale)
        if stale_path.is_file():
            stale_path.unlink()
            parent = stale_path.parent
            while parent != destination and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
    return destination


def render_to(
    deployment: ValidatedDeployment,
    output: Path | str,
    *,
    dry_run: bool = False,
) -> tuple[RenderedBundle, Path | None]:
    bundle = build_bundle(deployment)
    if dry_run:
        return bundle, None
    destination = write_bundle(bundle, output)
    return bundle, destination


def verify_manifest(root: Path | str) -> list[str]:
    root_path = Path(root).expanduser()
    manifest_path = root_path / "manifest.json"
    errors: list[str] = []
    if not manifest_path.is_file():
        return [f"manifest not found: {manifest_path}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"cannot read manifest: {exc}"]

    expected_hash = manifest.get("manifest_sha256")
    manifest_without_hash = dict(manifest)
    manifest_without_hash.pop("manifest_sha256", None)
    canonical = json.dumps(
        manifest_without_hash, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    if expected_hash != _sha256(canonical):
        errors.append("manifest_sha256 does not match manifest content")

    files = manifest.get("files")
    if not isinstance(files, dict):
        return [*errors, "manifest files entry is missing or invalid"]
    for relative, metadata in sorted(files.items()):
        try:
            path = root_path / _safe_relative(relative)
        except OperationError as exc:
            errors.append(str(exc))
            continue
        if not path.is_file():
            errors.append(f"missing rendered file: {relative}")
            continue
        content = path.read_bytes()
        if not isinstance(metadata, dict) or metadata.get("sha256") != _sha256(content):
            errors.append(f"hash mismatch: {relative}")
        elif metadata.get("size") != len(content):
            errors.append(f"size mismatch: {relative}")
    return errors


def cleanup_bundle(path: Path | str) -> None:
    shutil.rmtree(path, ignore_errors=True)