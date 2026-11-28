"""Deploy orchestration tests with a fake runner; Ansible is never invoked."""

from __future__ import annotations

from pathlib import Path

import pytest

import private_ai_deployment_kit.deploy as deploy_module
from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.deploy import DeployManager
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.runner import CommandResult
from tests.conftest import example_data, write_config
from tests.support import FakeRunner, write_env_file


def _deployment(tmp_path: Path, *, make_env: bool = True):
    data = example_data("minimal")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    if make_env:
        write_env_file(tmp_path / "pai.env", deployment)
    write_config(tmp_path, data)
    return deployment


def test_dry_run_does_not_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deployment = _deployment(tmp_path)
    state = tmp_path / "state"
    manager = DeployManager(deployment, runner=FakeRunner(), state_root=state)
    result = manager.run(dry_run=True)
    assert result.dry_run is True
    assert result.success is True
    assert not state.exists()
    assert not Path(result.bundle_path).exists()
    assert "ansible-playbook" in result.command[0]


def test_deploy_with_fake_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(tmp_path)
    monkeypatch.setattr(deploy_module, "command_exists", lambda name: name == "ansible-playbook")
    runner = FakeRunner()
    manager = DeployManager(deployment, runner=runner, state_root=tmp_path / "state")
    result = manager.run()
    assert result.success is True
    bundle = Path(result.bundle_path)
    assert (bundle / "ansible/playbook.yml").is_file()
    assert (bundle / "ansible/roles/common/tasks/main.yml").is_file()
    assert runner.calls
    call = runner.calls[0]
    assert call[0] == "ansible-playbook"
    assert call[1] == "-i"
    assert (bundle / "ansible/inventory.ini").is_file()
    assert runner.envs[0] is not None
    assert "ANSIBLE_CONFIG" in runner.envs[0]  # type: ignore[operator]


def test_inventory_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(tmp_path)
    monkeypatch.setattr(deploy_module, "command_exists", lambda name: True)
    inventory = tmp_path / "inventory.ini"
    inventory.write_text("[pai_hosts]\n10.0.0.99 ansible_host=10.0.0.99\n")
    runner = FakeRunner()
    manager = DeployManager(deployment, runner=runner, state_root=tmp_path / "state")
    result = manager.run(inventory=inventory)
    assert result.success is True
    assert str(inventory) in runner.calls[0]


def test_missing_inventory_fails(tmp_path: Path) -> None:
    deployment = _deployment(tmp_path)
    manager = DeployManager(deployment, runner=FakeRunner(), state_root=tmp_path / "state")
    with pytest.raises(OperationError, match="inventory file not found"):
        manager.run(inventory=tmp_path / "missing.ini")


def test_missing_env_file_fails_before_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(tmp_path, make_env=False)
    monkeypatch.setattr(deploy_module, "command_exists", lambda name: True)
    runner = FakeRunner()
    state = tmp_path / "state"
    manager = DeployManager(deployment, runner=runner, state_root=state)
    with pytest.raises(OperationError, match="env file not found"):
        manager.run()
    assert runner.calls == []
    assert not state.exists()


def test_ansible_failure_retains_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment = _deployment(tmp_path)
    monkeypatch.setattr(deploy_module, "command_exists", lambda name: True)
    runner = FakeRunner(
        lambda args: CommandResult(args=args, returncode=1, stderr="TASK FAILED")
    )
    manager = DeployManager(deployment, runner=runner, state_root=tmp_path / "state")
    with pytest.raises(OperationError, match="Ansible deployment failed") as exc:
        manager.run()
    assert "rendered bundle retained" in " ".join(exc.value.details)
    assert "TASK FAILED" in " ".join(exc.value.details)