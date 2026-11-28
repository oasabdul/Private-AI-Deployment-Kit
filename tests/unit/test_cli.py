"""CLI behaviour, exit codes, JSON output, and offline command paths."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import private_ai_deployment_kit.deploy as deploy_module
from private_ai_deployment_kit.cli import app
from tests.conftest import example_data, write_config

runner = CliRunner()


def _invoke(args: list[str], env: dict[str, str] | None = None):
    return runner.invoke(app, args, env=env or {})


def _combined(result) -> str:
    return f"{result.stdout}\n{result.stderr}\n{result.output}".lower()


def test_version_command() -> None:
    result = _invoke(["version"])
    assert result.exit_code == 0
    assert "private-ai-kit 0.1.0" in result.output
    assert "kubernetes: not supported" in result.output


def test_help_lists_required_commands() -> None:
    result = _invoke(["--help"])
    assert result.exit_code == 0
    for command in (
        "profiles",
        "validate",
        "render",
        "deploy",
        "health",
        "status",
        "upgrade",
        "backup",
        "demo",
        "version",
    ):
        assert command in result.output


def test_validate_examples() -> None:
    for filename in (
        "minimal.yaml",
        "single-server-production.yaml",
        "multi-model.yaml",
        "private-api.yaml",
        "monitored.yaml",
    ):
        result = _invoke(["validate", "--config", f"examples/{filename}"])
        assert result.exit_code == 0, result.output
        assert "valid" in result.output


def test_validate_json(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    result = _invoke(["validate", "--config", str(config), "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["valid"] is True
    assert payload["profile"] == "minimal"
    assert payload["services"] == ["runtime", "gateway"]


def test_validate_invalid_exit_3(tmp_path: Path) -> None:
    data = example_data("minimal")
    data["spec"]["runtime"]["unknown"] = True
    config = write_config(tmp_path, data)
    result = _invoke(["validate", "--config", str(config)])
    assert result.exit_code == 3
    assert "schema" in _combined(result)


def test_validate_invalid_json_error_envelope(tmp_path: Path) -> None:
    data = example_data("minimal")
    data["spec"]["runtime"]["unknown"] = True
    config = write_config(tmp_path, data)
    result = _invoke(["validate", "--config", str(config), "--json"])
    assert result.exit_code == 3
    payload = json.loads(result.stdout)
    assert payload["error"]["type"] == "invalid_config_error"
    assert payload["error"]["details"]


def test_validate_unsupported_profile_exit_4(tmp_path: Path) -> None:
    data = example_data("minimal")
    data["spec"]["profile"] = "multi-node"
    config = write_config(tmp_path, data)
    result = _invoke(["validate", "--config", str(config)])
    assert result.exit_code == 4


def test_render_actual_and_json(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("monitored"))
    output = tmp_path / "rendered"
    result = _invoke(
        [
            "render",
            "--profile",
            "monitored",
            "--config",
            str(config),
            "--output",
            str(output),
            "--json",
        ]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["profile"] == "monitored"
    assert payload["file_count"] > 10
    assert payload["manifest"]["kind"] == "DeploymentManifest"
    assert (output / "compose.yaml").is_file()
    assert (output / "manifest.json").is_file()


def test_render_dry_run_writes_nothing(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    output = tmp_path / "would-render"
    result = _invoke(
        [
            "render",
            "--profile",
            "minimal",
            "--config",
            str(config),
            "--output",
            str(output),
            "--dry-run",
        ]
    )
    assert result.exit_code == 0, result.output
    assert "dry run" in _combined(result)
    assert not output.exists()


def test_render_refuses_unmanaged_directory(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    output = tmp_path / "unmanaged"
    output.mkdir()
    (output / "keep.txt").write_text("user content")
    result = _invoke(
        [
            "render",
            "--profile",
            "minimal",
            "--config",
            str(config),
            "--output",
            str(output),
        ]
    )
    assert result.exit_code == 1
    assert "refusing" in _combined(result)


def test_deploy_dry_run_needs_no_ansible(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    state = tmp_path / "state"
    result = _invoke(
        [
            "deploy",
            "--profile",
            "minimal",
            "--config",
            str(config),
            "--dry-run",
        ],
        env={"DEPLOY_KIT_STATE_DIR": str(state)},
    )
    assert result.exit_code == 0, result.output
    assert "dry run" in result.output.lower()
    assert "ansible-playbook" in result.output
    assert not state.exists()


def test_deploy_missing_ansible_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deploy_module, "command_exists", lambda name: False)
    config = write_config(tmp_path, example_data("minimal"))
    state = tmp_path / "state"
    result = _invoke(
        ["deploy", "--profile", "minimal", "--config", str(config), "--yes"],
        env={"DEPLOY_KIT_STATE_DIR": str(state)},
    )
    assert result.exit_code == 1
    assert "ansible-playbook is not installed" in _combined(result)


def test_backup_dry_run(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    output = tmp_path / "backup"
    result = _invoke(
        ["backup", "--config", str(config), "--output", str(output), "--dry-run"],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )
    assert result.exit_code == 0, result.output
    assert "dry run" in _combined(result)
    assert not output.exists()


def test_upgrade_dry_run_without_state(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    result = _invoke(
        ["upgrade", "--profile", "minimal", "--config", str(config), "--dry-run"],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )
    assert result.exit_code == 0, result.output
    assert "dry run" in _combined(result)
    assert not (tmp_path / "state").exists()


def test_rollback_without_previous_fails(tmp_path: Path) -> None:
    config = write_config(tmp_path, example_data("minimal"))
    result = _invoke(
        ["rollback", "--config", str(config), "--yes"],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )
    assert result.exit_code == 1
    assert "no previous release" in _combined(result)


def test_demo_with_output(tmp_path: Path) -> None:
    output = tmp_path / "demo"
    result = _invoke(["demo", "--output", str(output)])
    assert result.exit_code == 0, result.output
    assert (output / "minimal/manifest.json").is_file()
    assert (output / "single-server-production/manifest.json").is_file()
    assert (output / "monitored/manifest.json").is_file()
    assert "private-ai-kit demo" in result.output
    assert "Next steps" in result.output


def test_health_invalid_config_json(tmp_path: Path) -> None:
    data = example_data("minimal")
    del data["spec"]["target"]
    config = write_config(tmp_path, data)
    result = _invoke(["health", "--config", str(config), "--json"])
    assert result.exit_code == 3
    assert json.loads(result.stdout)["error"]["type"] == "invalid_config_error"


def test_missing_config_fails_with_exit_3(tmp_path: Path) -> None:
    result = _invoke(["validate", "--config", str(tmp_path / "missing.yaml")])
    assert result.exit_code == 3
    assert "not found" in _combined(result)