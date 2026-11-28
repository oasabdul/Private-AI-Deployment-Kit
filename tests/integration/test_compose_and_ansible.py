"""Integration tests: real Docker Compose CLI and Ansible syntax checking.

Run explicitly with: pytest -m integration
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from private_ai_deployment_kit.config import load_deployment
from private_ai_deployment_kit.renderer import render_to

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.integration
def test_rendered_compose_with_real_compose_cli(tmp_path: Path) -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker CLI is not installed")
    if subprocess.run(["docker", "compose", "version"], capture_output=True).returncode != 0:
        pytest.skip("docker compose plugin is not available")

    deployment = load_deployment(ROOT / "examples/minimal.yaml", env={})
    destination = tmp_path / "rendered"
    render_to(deployment, destination)
    validation_env = tmp_path / "validation.env"
    lines = ["PAI_LOG_LEVEL=info", "DEPLOY_KIT_SECRETS_DIR=/tmp/pai-integration-secrets"]
    validation_env.write_text("\n".join(lines) + "\n")
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(validation_env),
            "-f",
            str(destination / "compose.yaml"),
            "config",
            "-q",
        ],
        capture_output=True,
        text=True,
        cwd=destination,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.integration
def test_ansible_playbooks_syntax_check() -> None:
    ansible = shutil.which("ansible-playbook")
    if ansible is None:
        pytest.skip("ansible-playbook is not installed")
    result = subprocess.run(
        [
            "ansible-playbook",
            "-i",
            "localhost,",
            "-c",
            "local",
            "playbooks/site.yml",
            "--syntax-check",
        ],
        cwd=ROOT / "deploy/ansible",
        capture_output=True,
        text=True,
        env={"ANSIBLE_CONFIG": str(ROOT / "deploy/ansible/ansible.cfg"), "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 0, result.stderr