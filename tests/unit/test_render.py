"""Rendering, manifest, determinism, secret-safety, and Compose validation tests."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from private_ai_deployment_kit.config import load_deployment
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import (
    build_bundle,
    render_to,
    verify_manifest,
)
from tests.conftest import EXAMPLE_FILES, EXAMPLES
from tests.support import write_env_file

EXPECTED_SERVICES = {
    "minimal": {"runtime", "gateway"},
    "single-server-production": {
        "runtime",
        "gateway",
        "caddy",
        "postgres",
        "redis",
        "metering-migrate",
        "metering",
        "prometheus",
        "grafana",
    },
    "multi-model": {"runtime-chat", "runtime-code", "gateway"},
    "private-api": {
        "gateway",
        "postgres",
        "redis",
        "metering-migrate",
        "metering",
        "security-migrate",
        "security",
    },
    "monitored": {
        "runtime",
        "gateway",
        "prometheus",
        "grafana",
        "alertmanager",
        "node-exporter",
        "dcgm-exporter",
    },
}

HEALTH_SERVICES = {
    "runtime",
    "gateway",
    "postgres",
    "redis",
    "metering",
    "security",
    "prometheus",
    "grafana",
    "alertmanager",
}


def _load(profile: str):
    return load_deployment(EXAMPLES / EXAMPLE_FILES[profile], env={})


@pytest.mark.parametrize("profile", EXAMPLE_FILES)
def test_render_every_profile(profile: str, tmp_path: Path) -> None:
    deployment = _load(profile)
    bundle, destination = render_to(deployment, tmp_path / profile)
    assert destination is not None
    assert (destination / "compose.yaml").is_file()
    assert (destination / "env/.env.example").is_file()
    assert (destination / "gateway/config.yaml").is_file()
    assert (destination / "README.md").is_file()
    assert (destination / "manifest.json").is_file()
    assert (destination / "ansible/inventory.ini").is_file()
    assert (destination / "ansible/playbook.yml").is_file()
    assert (destination / "ansible/ansible.cfg").is_file()

    compose = yaml.safe_load((destination / "compose.yaml").read_text())
    assert set(compose["services"]) == EXPECTED_SERVICES[profile]
    assert compose["name"] == deployment.plan.project_name
    assert set(compose["networks"]) == {"edge", "backend"}
    for name, service in compose["services"].items():
        expected_restart = "no" if name.endswith("-migrate") else "unless-stopped"
        assert service.get("restart") == expected_restart, name
        assert "privileged" not in service, name
        assert service.get("logging", {}).get("driver") == "json-file", name
        if name in HEALTH_SERVICES:
            assert "healthcheck" in service, name
            assert service["healthcheck"]["test"], name
    assert (destination / "prometheus/prometheus.yml").exists() is (
        "prometheus" in EXPECTED_SERVICES[profile]
    )
    assert (destination / "grafana/provisioning/datasources/datasources.yaml").exists() is (
        "grafana" in EXPECTED_SERVICES[profile]
    )
    assert (destination / "caddy/Caddyfile").exists() is (
        "caddy" in EXPECTED_SERVICES[profile]
    )
    assert verify_manifest(destination) == []
    assert bundle.deployment.profile.name == profile


@pytest.mark.parametrize("profile", EXAMPLE_FILES)
def test_compose_config_validates_when_available(profile: str, tmp_path: Path) -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not available")
    version = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if version.returncode != 0:
        pytest.skip("docker compose plugin not available")

    deployment = _load(profile)
    destination = tmp_path / profile
    render_to(deployment, destination)
    env_file = write_env_file(tmp_path / "validation.env", deployment)
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(destination / "compose.yaml"),
            "config",
            "-q",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=destination,
    )
    assert result.returncode == 0, result.stderr


def test_compose_env_contains_only_references() -> None:
    deployment = _load("single-server-production")
    compose_text = build_bundle(deployment).files["compose.yaml"].decode()
    assert "${POSTGRES_PASSWORD}" in compose_text
    assert "${REDIS_PASSWORD}" in compose_text
    assert "${GRAFANA_ADMIN_PASSWORD}" in compose_text
    assert "${METERING_API_KEY}" in compose_text


def test_no_secret_values_rendered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sentinel = "SENTINEL-SECRET-VALUE-123"
    for name in (
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "METERING_API_KEY",
        "GRAFANA_ADMIN_PASSWORD",
        "HF_TOKEN",
    ):
        monkeypatch.setenv(name, sentinel)
    deployment = _load("single-server-production")
    destination = tmp_path / "rendered"
    render_to(deployment, destination)
    for path in destination.rglob("*"):
        if path.is_file():
            assert sentinel not in path.read_text(encoding="utf-8", errors="ignore"), path
    env_example = (destination / "env/.env.example").read_text()
    for name in deployment.secret_names:
        assert f"{name}=\n" in env_example
        assert f"{name}={sentinel}" not in env_example


def test_deterministic_rendering(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1735689600")
    deployment = _load("monitored")
    first = tmp_path / "first"
    second = tmp_path / "second"
    bundle_one, _ = render_to(deployment, first)
    bundle_two, _ = render_to(deployment, second)
    assert bundle_one.manifest == bundle_two.manifest
    assert bundle_one.manifest_sha256 == bundle_two.manifest_sha256
    first_files = sorted(path.relative_to(first) for path in first.rglob("*") if path.is_file())
    second_files = sorted(path.relative_to(second) for path in second.rglob("*") if path.is_file())
    assert first_files == second_files
    for relative in first_files:
        assert (first / relative).read_bytes() == (second / relative).read_bytes()


def test_manifest_content(tmp_path: Path) -> None:
    deployment = _load("multi-model")
    bundle, destination = render_to(deployment, tmp_path / "bundle")
    manifest = json.loads((destination / "manifest.json").read_text())
    assert manifest["kind"] == "DeploymentManifest"
    assert manifest["apiVersion"] == "pai/v1"
    assert manifest["profile"] == "multi-model"
    assert manifest["config_name"] == "gpu-multi"
    assert manifest["config_sha256"] == deployment.config_sha256
    assert manifest["versions"]["kit"] == "0.1.0"
    assert manifest["versions"]["compose_spec"] == "v2"
    assert "runtime-chat" in manifest["images"]
    assert "runtime-code" in manifest["images"]
    assert manifest["files"]["compose.yaml"]["sha256"]
    assert manifest["manifest_sha256"] == bundle.manifest_sha256
    assert len(manifest["files"]) == len(bundle.files) - 1


def test_manifest_tamper_detected(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("minimal"), destination)
    compose = destination / "compose.yaml"
    compose.write_text(compose.read_text() + "\n# tampered\n")
    errors = verify_manifest(destination)
    assert any("hash mismatch: compose.yaml" in error for error in errors)


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    destination = tmp_path / "dry"
    bundle, written = render_to(_load("minimal"), destination, dry_run=True)
    assert written is None
    assert not destination.exists()
    assert bundle.files
    assert bundle.summary(dry_run=True)["dry_run"] is True


def test_unmanaged_non_empty_directory_refused(tmp_path: Path) -> None:
    destination = tmp_path / "unmanaged"
    destination.mkdir()
    (destination / "notes.txt").write_text("user data")
    with pytest.raises(OperationError, match="refusing"):
        render_to(_load("minimal"), destination)


def test_managed_rerender_removes_stale_files(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("single-server-production"), destination)
    assert (destination / "caddy/Caddyfile").is_file()
    render_to(_load("minimal"), destination)
    assert not (destination / "caddy/Caddyfile").exists()
    assert verify_manifest(destination) == []
    assert (destination / "compose.yaml").is_file()


def test_safe_rerender_keeps_unknown_user_file(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("minimal"), destination)
    user_file = destination / "user-notes.md"
    user_file.write_text("keep me")
    render_to(_load("minimal"), destination)
    assert user_file.read_text() == "keep me"


def test_gateway_config_uses_keys_file_and_models(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("multi-model"), destination)
    gateway = yaml.safe_load((destination / "gateway/config.yaml").read_text())
    assert gateway["apiVersion"] == "pai/v1"
    assert gateway["kind"] == "GatewayConfig"
    assert gateway["spec"]["server"] == {"host": "0.0.0.0", "port": 8080}
    assert gateway["spec"]["auth"]["enabled"] is True
    assert gateway["spec"]["auth"]["mode"] == "local"
    assert gateway["spec"]["auth"]["keys_file"] == "/etc/pai/secrets/gateway_keys.yaml"
    assert "listen" not in gateway["spec"]
    assert "metrics" not in gateway["spec"]
    aliases = [model["alias"] for model in gateway["spec"]["models"]]
    assert aliases == ["chat", "code"]
    assert gateway["spec"]["models"][0]["upstream"] == "http://runtime-chat:8000"
    assert gateway["spec"]["models"][1]["upstream"] == "http://runtime-code:8000"


def test_private_api_external_gateway_upstream(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("private-api"), destination)
    compose = yaml.safe_load((destination / "compose.yaml").read_text())
    assert "runtime" not in compose["services"]
    gateway = yaml.safe_load((destination / "gateway/config.yaml").read_text())
    assert gateway["spec"]["models"][0]["upstream"] == "http://10.0.0.30:8000"
    assert gateway["spec"]["auth"]["mode"] == "security-service"
    assert gateway["spec"]["auth"]["security_service_url"] == "http://security:8443"
    assert gateway["spec"]["metering"]["api_key"] == "${METERING_API_KEY}"
    assert "security" not in gateway["spec"]
    assert "security" in compose["services"]
    assert "metering" in compose["services"]
    assert "security-migrate" in compose["services"]
    assert "metering-migrate" in compose["services"]
    security_env = compose["services"]["security"]["environment"]
    assert security_env["SECURITY_DATABASE_URL"].endswith("/pai_security")
    migration = compose["services"]["security-migrate"]
    assert "--no-bootstrap" in migration["command"]
    assert (destination / "postgres/init.sql").is_file()
    postgres_volumes = compose["services"]["postgres"].get("volumes", [])
    assert any(
        str(volume.get("source", "")).endswith("postgres/init.sql")
        for volume in postgres_volumes
        if isinstance(volume, dict)
    )


def test_private_api_ignores_gpu_reservations(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("private-api"), destination)
    compose_text = (destination / "compose.yaml").read_text()
    assert "driver: nvidia" not in compose_text


def test_monitored_prometheus_and_alerts(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("monitored"), destination)
    prometheus = yaml.safe_load((destination / "prometheus/prometheus.yml").read_text())
    jobs = {job["job_name"] for job in prometheus["scrape_configs"]}
    assert {"gateway", "runtime-chat", "node-exporter", "dcgm-exporter"} <= jobs
    alerts = yaml.safe_load((destination / "prometheus/alerts.yml").read_text())
    alert_names = {
        rule["alert"]
        for group in alerts["groups"]
        for rule in group["rules"]
    }
    assert {"PaiGatewayDown", "PaiRuntimeDown", "PaiGpuSaturated"} <= alert_names
    assert "alerting" in prometheus


def test_ansible_artifacts_in_bundle(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    deployment = _load("single-server-production")
    render_to(deployment, destination)
    inventory = (destination / "ansible/inventory.ini").read_text()
    assert "10.0.0.11" in inventory
    assert "ansible_user=ubuntu" in inventory
    playbook = yaml.safe_load((destination / "ansible/playbook.yml").read_text())
    play = playbook[0]
    assert play["hosts"] == "pai_hosts"
    role_names = [entry["role"] for entry in play["roles"]]
    assert role_names == ["common", "docker", "nvidia", "inference", "monitoring", "security"]
    for role in role_names:
        assert (destination / "ansible/roles" / role / "tasks/main.yml").is_file()
    assert play["vars"]["pai_monitoring_enabled"] is True
    assert play["vars"]["pai_gpu_enabled"] is True
    assert play["vars"]["pai_prometheus_port"] == 9090
    assert play["vars"]["pai_grafana_port"] == 3000
    assert play["vars"]["pai_alertmanager_enabled"] is False


def test_external_private_api_playbook_disables_gpu_roles(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("private-api"), destination)
    playbook = yaml.safe_load((destination / "ansible/playbook.yml").read_text())
    play = playbook[0]
    assert play["vars"]["pai_gpu_enabled"] is False
    assert play["vars"]["pai_nvidia_runtime_enabled"] is False
    assert play["vars"]["pai_monitoring_enabled"] is False


def test_rendered_readme_operations(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("single-server-production"), destination)
    text = (destination / "README.md").read_text()
    assert "private-ai-kit backup" in text
    assert "private-ai-kit upgrade" in text
    assert "private-ai-kit rollback" in text
    assert "docker compose --env-file /etc/pai/pai.env" in text
    assert "never" in text.lower()


def test_manifest_rejects_unsafe_relative_path(tmp_path: Path) -> None:
    destination = tmp_path / "bundle"
    render_to(_load("minimal"), destination)
    manifest = json.loads((destination / "manifest.json").read_text())
    manifest["files"]["../escape"] = {"sha256": "0" * 64, "size": 1}
    manifest["manifest_sha256"] = "bogus"
    (destination / "manifest.json").write_text(json.dumps(manifest))
    errors = verify_manifest(destination)
    assert errors
    assert any("unsafe" in error for error in errors)