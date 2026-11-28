"""Offline deterministic demo: render and validate three profiles."""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import RenderedBundle, build_bundle, write_bundle
from private_ai_deployment_kit.runner import SubprocessRunner, command_exists
from private_ai_deployment_kit.validation import ValidatedDeployment

DEMO_PROFILES = ("minimal", "single-server-production", "monitored")


def _base_config(name: str, profile: str) -> dict[str, Any]:
    return {
        "apiVersion": "pai/v1",
        "kind": "DeploymentConfig",
        "metadata": {"name": name},
        "spec": {
            "target": {"host": "10.0.0.11", "ssh_user": "ubuntu", "ssh_port": 22},
            "profile": profile,
            "gpu": {"model": "NVIDIA RTX PRO 6000 Blackwell", "count": 1},
            "model": {
                "alias": "chat",
                "id": "Qwen/Qwen2.5-7B-Instruct",
                "revision": "main",
                "source": "local",
                "path": "/var/lib/pai/models/Qwen/Qwen2.5-7B-Instruct/main",
            },
            "runtime": {
                "engine": "vllm",
                "image": "vllm/vllm-openai:v0.6.3",
                "port": 8000,
                "tensor_parallel_size": 1,
            },
            "gateway": {"port": 8080, "public_url": "https://inference.example.com"},
            "data_dir": "/var/lib/pai",
            "secrets": {"env_file": "/etc/pai/pai.env"},
            "observability": {"enabled": profile != "minimal", "grafana_port": 3000},
            "tls": {"enabled": False, "mode": "external", "email": None},
        },
    }


def demo_config(profile: str) -> dict[str, Any]:
    if profile not in DEMO_PROFILES:
        raise ValueError(f"demo does not include profile {profile}")
    config = _base_config(f"demo-{profile.replace('_', '-')}", profile)
    if profile == "single-server-production":
        config["spec"]["tls"] = {
            "enabled": True,
            "mode": "caddy",
            "email": "ops@example.com",
        }
    return config


def demo_deployments() -> list[ValidatedDeployment]:
    return [
        parse_deployment(
            demo_config(profile),
            env={"DEPLOY_KIT_PROFILE": "", "PAI_CONFIG_FILE": ""},
        )
        for profile in DEMO_PROFILES
    ]


def _validation_env(bundle: RenderedBundle) -> dict[str, str]:
    values = {
        "PAI_LOG_LEVEL": "info",
        "PAI_LOG_FORMAT": "json",
        "DEPLOY_KIT_SECRETS_DIR": "/tmp/pai-demo-secrets",
    }
    for name in bundle.deployment.secret_names:
        values[name] = "demo-placeholder-not-a-secret"
    return values


def _compose_available() -> tuple[bool, str]:
    if not command_exists("docker"):
        return False, "docker CLI not found; skipped docker compose config"
    result = SubprocessRunner().run(["docker", "compose", "version"], timeout=15)
    if not result.ok:
        return False, "docker compose plugin not available; skipped docker compose config"
    return True, "docker compose available"


@dataclass(frozen=True)
class DemoProfileResult:
    profile: str
    output: str
    service_count: int
    file_count: int
    manifest_sha256: str
    compose_validation: str
    compose_detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "output": self.output,
            "service_count": self.service_count,
            "file_count": self.file_count,
            "manifest_sha256": self.manifest_sha256,
            "compose_validation": self.compose_validation,
            "compose_detail": self.compose_detail,
        }


@dataclass(frozen=True)
class DemoResult:
    output: str
    temporary: bool
    profiles: tuple[DemoProfileResult, ...]
    compose_available: bool
    compose_message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "output": self.output,
            "temporary": self.temporary,
            "compose_available": self.compose_available,
            "compose_message": self.compose_message,
            "profiles": [profile.to_dict() for profile in self.profiles],
        }


def _validate_compose(bundle: RenderedBundle, output: Path, env_file: Path) -> tuple[str, str]:
    env_file.write_text(
        "".join(f"{key}={value}\n" for key, value in sorted(_validation_env(bundle).items())),
        encoding="utf-8",
    )
    result = SubprocessRunner().run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(output / "compose.yaml"),
            "config",
            "-q",
        ],
        cwd=output,
        timeout=60,
    )
    if not result.ok:
        detail = (result.stderr or result.stdout).strip()
        raise OperationError(
            f"docker compose config failed for profile {bundle.deployment.profile.name}",
            details=[detail[-3000:]],
        )
    return "ok", "docker compose config passed"


def run_demo(output: Path | None = None) -> DemoResult:
    if output is None:
        output_root = Path(tempfile.mkdtemp(prefix="pai-demo-"))
        temporary = True
    else:
        output_root = Path(output).expanduser()
        output_root.mkdir(parents=True, exist_ok=True)
        temporary = False

    compose_available, compose_message = _compose_available()
    try:
        profile_results: list[DemoProfileResult] = []
        validation_dir = Path(tempfile.mkdtemp(prefix="pai-demo-env-"))
        try:
            for deployment in demo_deployments():
                profile_dir = output_root / deployment.profile.name
                bundle = build_bundle(deployment)
                write_bundle(bundle, profile_dir)
                if compose_available:
                    validation, detail = _validate_compose(
                        bundle, profile_dir, validation_dir / "validation.env"
                    )
                else:
                    validation, detail = "skipped", compose_message
                profile_results.append(
                    DemoProfileResult(
                        profile=deployment.profile.name,
                        output=str(profile_dir),
                        service_count=len(deployment.plan.service_names()),
                        file_count=len(bundle.files),
                        manifest_sha256=bundle.manifest_sha256,
                        compose_validation=validation,
                        compose_detail=detail,
                    )
                )
        finally:
            shutil.rmtree(validation_dir, ignore_errors=True)
    except BaseException:
        if temporary:
            shutil.rmtree(output_root, ignore_errors=True)
        raise

    return DemoResult(
        output=str(output_root),
        temporary=temporary,
        profiles=tuple(profile_results),
        compose_available=compose_available,
        compose_message=compose_message,
    )


def demo_summary_json(result: DemoResult) -> str:
    return json.dumps(result.to_dict(), indent=2, sort_keys=True)