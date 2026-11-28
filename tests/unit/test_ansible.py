"""Static validation of Ansible roles and playbooks without running Ansible."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / "deploy/ansible"
ROLES = ANSIBLE / "roles"
ROLE_NAMES = ["common", "docker", "nvidia", "inference", "monitoring", "security"]


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _iter_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for task in tasks:
        collected.append(task)
        for key in ("block", "rescue", "always"):
            if key in task and isinstance(task[key], list):
                collected.extend(_iter_tasks(task[key]))
    return collected


TASK_CONTROL_KEYS = {
    "name",
    "when",
    "register",
    "until",
    "retries",
    "delay",
    "loop",
    "notify",
    "changed_when",
    "failed_when",
    "become",
    "no_log",
    "delegate_to",
    "listen",
    "tags",
}
MODULE_KEYS = {
    "command",
    "shell",
    "raw",
    "script",
    "copy",
    "template",
    "file",
    "package",
    "apt_repository",
    "yum_repository",
    "systemd",
    "uri",
    "assert",
    "stat",
    "slurp",
    "get_url",
    "group",
    "user",
    "debug",
    "meta",
    "set_fact",
}


def _module_of(task: dict[str, Any]) -> str | None:
    if "block" in task:
        return "block"
    for key in task:
        if key in TASK_CONTROL_KEYS:
            continue
        if "." in key or key in MODULE_KEYS:
            return key
    return None


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_role_structure_and_yaml(role: str) -> None:
    role_dir = ROLES / role
    assert role_dir.is_dir()
    for required in ("tasks/main.yml", "handlers/main.yml", "defaults/main.yml", "meta/main.yml", "README.md"):
        assert (role_dir / required).is_file(), f"{role} missing {required}"
    for path in role_dir.rglob("*.yml"):
        assert _yaml(path) is not None, path


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_role_tasks_use_modules_and_are_idempotent(role: str) -> None:
    tasks = _iter_tasks(_yaml(ROLES / role / "tasks/main.yml"))
    assert tasks
    for task in tasks:
        module = _module_of(task)
        assert module is not None, f"task has no module in {role}: {task}"
        if module == "block":
            continue
        if module in {"shell", "raw", "script"}:
            pytest.fail(f"disallowed {module} module in {role}: {task.get('name')}")
        if module == "command":
            assert (
                "changed_when" in task
                or "creates" in task
                or "removes" in task
            ), f"command without changed_when/creates in {role}: {task.get('name')}"


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_handlers_parse_and_restart_handlers_exist(role: str) -> None:
    handlers = _yaml(ROLES / role / "handlers/main.yml")
    assert isinstance(handlers, list)
    names = [handler.get("name", "") for handler in handlers]
    if role in {"docker", "nvidia"}:
        assert any("restart docker" in name.lower() for name in names)
    if role == "inference":
        assert any("restart" in name.lower() for name in names)
    if role == "common":
        assert any("sysctl" in name.lower() for name in names)
    if role == "security":
        assert any("ssh" in name.lower() for name in names)
        assert any("fail2ban" in name.lower() for name in names)


def test_expected_role_behaviour() -> None:
    common_text = (ROLES / "common/tasks/main.yml").read_text()
    docker_text = (ROLES / "docker/tasks/main.yml").read_text()
    nvidia_text = (ROLES / "nvidia/tasks/main.yml").read_text()
    inference_text = (ROLES / "inference/tasks/main.yml").read_text()
    monitoring_text = (ROLES / "monitoring/tasks/main.yml").read_text()
    security_text = (ROLES / "security/tasks/main.yml").read_text()

    assert "ansible.builtin.package" in common_text
    assert "ansible.builtin.template" in common_text
    assert "apt_repository" in docker_text
    assert "yum_repository" in docker_text
    assert "daemon.json.j2" in docker_text
    assert "Restart Docker" in docker_text
    assert "nvidia-smi" in nvidia_text
    assert "pai_install_nvidia_driver" in nvidia_text
    assert "docker" in nvidia_text and "nvidia" in nvidia_text
    assert "ansible.builtin.copy" in inference_text
    assert "pull" in inference_text
    assert "up" in inference_text
    assert "uri" in inference_text
    assert "/health" in inference_text
    assert "/ready" in inference_text
    assert "uri" in monitoring_text
    assert "pai_confirm_security_changes" in security_text
    assert "ufw" in security_text.lower()
    assert "fail2ban" in security_text.lower()
    assert "pai_confirm_ssh_changes" in security_text


def test_no_hardcoded_plaintext_credentials() -> None:
    for path in ANSIBLE.rglob("*"):
        if not path.is_file() or path.suffix not in {".yml", ".yaml", ".j2"}:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if "pai_ssh_password_authentication" in line or "pai_ssh_permit_root_login" in line:
                continue
            if "become_ask_pass" in line:
                continue
            match = re.search(
                r"(?i)(password|api_key|secret|token)\s*[:=]\s*[\"']?([A-Za-z0-9][^\s\"']{2,})",
                line,
            )
            assert not match, f"possible hardcoded credential in {path}: {line.strip()}"


def test_nvidia_driver_installation_disabled_by_default() -> None:
    defaults = _yaml(ROLES / "nvidia/defaults/main.yml")
    assert defaults["pai_install_nvidia_driver"] is False
    assert defaults["pai_nvidia_validate_container"] is False
    tasks = _yaml(ROLES / "nvidia/tasks/main.yml")
    text = str(tasks)
    assert "never installs NVIDIA drivers" in text


def test_security_defaults_are_safe() -> None:
    defaults = _yaml(ROLES / "security/defaults/main.yml")
    assert defaults["pai_security_enabled"] is False
    assert defaults["pai_confirm_security_changes"] is False
    assert defaults["pai_ssh_hardening"] is False
    assert defaults["pai_confirm_ssh_changes"] is False
    assert defaults["pai_ssh_password_authentication"] == "yes"


def test_playbooks_parse_and_roles_exist() -> None:
    playbook_paths = sorted((ANSIBLE / "playbooks").glob("*.yml"))
    assert playbook_paths
    for path in playbook_paths:
        document = _yaml(path)
        assert isinstance(document, list), path
        for play in document:
            assert "hosts" in play, path
            for role_entry in play.get("roles", []):
                role = role_entry["role"] if isinstance(role_entry, dict) else role_entry
                assert (ROLES / role / "tasks/main.yml").is_file(), f"{path}: missing role {role}"


def test_ansible_config_points_to_roles() -> None:
    config = (ANSIBLE / "ansible.cfg").read_text()
    assert "roles_path = roles" in config
    assert "host_key_checking = True" in config
    requirements = (ANSIBLE / "requirements.yml").read_text()
    assert "collections: []" in requirements


def test_no_kubernetes_manifests_in_deploy() -> None:
    for path in ANSIBLE.rglob("*"):
        if path.is_file() and path.suffix in {".yml", ".yaml"}:
            text = path.read_text(encoding="utf-8")
            assert "apiVersion: apps/v1" not in text
            assert "kind: Deployment\n" not in text
            assert "helm" not in text.lower() or "no helm" in text.lower()