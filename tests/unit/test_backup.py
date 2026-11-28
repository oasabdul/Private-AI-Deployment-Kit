"""Backup creation, secret exclusion, checksums, and failure cleanup."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from private_ai_deployment_kit.backup import BackupManager, verify_backup
from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import build_bundle, write_bundle
from private_ai_deployment_kit.runner import CommandResult
from tests.conftest import example_data, write_config
from tests.support import FakeRunner


def _minimal(tmp_path: Path):
    data = example_data("minimal")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    rendered = tmp_path / "rendered"
    write_bundle(build_bundle(deployment), rendered)
    (rendered / ".env").write_text("POSTGRES_PASSWORD=should-not-be-copied")
    (rendered / "gateway_keys.yaml").write_text("keys: secret")
    config_path = write_config(tmp_path, data)
    return deployment, rendered, config_path


def _private_api(tmp_path: Path):
    data = example_data("private-api")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    rendered = tmp_path / "rendered"
    write_bundle(build_bundle(deployment), rendered)
    (rendered / ".env").write_text("POSTGRES_PASSWORD=should-not-be-copied")
    (rendered / "gateway_keys.yaml").write_text("keys: secret")
    config_path = write_config(tmp_path, data)
    return deployment, rendered, config_path


def test_backup_without_database_or_volumes(tmp_path: Path) -> None:
    deployment, rendered, config_path = _minimal(tmp_path)
    runner = FakeRunner()
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=runner,
        compose_file=rendered / "compose.yaml",
    )
    output = tmp_path / "backup"
    summary = manager.run(output)
    assert summary.database_dumped is False
    assert summary.volume_count == 0
    assert runner.calls == []
    assert (output / "files/deployment.yaml").is_file()
    assert (output / "files/rendered/compose.yaml").is_file()
    assert not (output / "files/rendered/.env").exists()
    assert not (output / "files/rendered/gateway_keys.yaml").exists()
    assert (output / "database/pai.sql").exists() is False
    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["kind"] == "BackupMetadata"
    assert metadata["database"]["dumped"] is False
    assert metadata["model_files_included"] is False
    assert (output / "checksums.sha256").is_file()
    assert verify_backup(output) == []


def test_backup_dry_run_writes_nothing(tmp_path: Path) -> None:
    data = example_data("minimal")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    config_path = write_config(tmp_path, data)
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        state_root=tmp_path / "state",
    )
    output = tmp_path / "backup"
    summary = manager.run(output, dry_run=True)
    assert summary.dry_run is True
    assert summary.rendered_source is None
    assert not output.exists()


def test_backup_requires_rendered_files(tmp_path: Path) -> None:
    data = example_data("minimal")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    config_path = write_config(tmp_path, data)
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        state_root=tmp_path / "state",
    )
    with pytest.raises(OperationError, match="rendered"):
        manager.run(tmp_path / "backup")


def test_backup_refuses_non_empty_output(tmp_path: Path) -> None:
    deployment, rendered, config_path = _minimal(tmp_path)
    output = tmp_path / "backup"
    output.mkdir()
    (output / "existing.txt").write_text("do not overwrite")
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        compose_file=rendered / "compose.yaml",
    )
    with pytest.raises(OperationError, match="not empty"):
        manager.run(output)
    assert (output / "existing.txt").read_text() == "do not overwrite"


def test_backup_with_database_and_volumes(tmp_path: Path) -> None:
    deployment, rendered, config_path = _private_api(tmp_path)

    def handler(args: tuple[str, ...]) -> CommandResult:
        if "pg_dump" in args:
            return CommandResult(args=args, returncode=0, stdout="CREATE TABLE t (id int);\n")
        if "volume" in args and "ls" in args:
            return CommandResult(
                args=args,
                returncode=0,
                stdout="pai-api-01_pai-postgres-data\npai-api-01_pai-redis-data\n",
            )
        if "volume" in args and "inspect" in args:
            name = args[-1]
            return CommandResult(
                args=args,
                returncode=0,
                stdout=json.dumps([{"Name": name, "Driver": "local", "Labels": {}}]),
            )
        return CommandResult(args=args, returncode=0)

    runner = FakeRunner(handler)
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=runner,
        compose_file=rendered / "compose.yaml",
    )
    output = tmp_path / "backup"
    summary = manager.run(output)
    assert summary.database_dumped is True
    assert summary.volume_count == 2
    assert "CREATE TABLE" in (output / "database/pai.sql").read_text()
    volumes = json.loads((output / "volumes.json").read_text())
    assert len(volumes) == 2
    metadata = json.loads((output / "metadata.json").read_text())
    assert metadata["database"]["dumped"] is True
    assert metadata["volumes"] == [
        "pai-api-01_pai-postgres-data",
        "pai-api-01_pai-redis-data",
    ]
    assert not (output / "files/rendered/.env").exists()
    assert verify_backup(output) == []


def test_database_failure_cleans_partial_backup(tmp_path: Path) -> None:
    deployment, rendered, config_path = _private_api(tmp_path)
    runner = FakeRunner(
        lambda args: CommandResult(args=args, returncode=1, stderr="pg_dump failed")
    )
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=runner,
        compose_file=rendered / "compose.yaml",
    )
    output = tmp_path / "backup"
    with pytest.raises(OperationError, match="dump failed"):
        manager.run(output)
    assert not output.exists()


def test_checksum_verification_detects_tamper(tmp_path: Path) -> None:
    deployment, rendered, config_path = _minimal(tmp_path)
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        compose_file=rendered / "compose.yaml",
    )
    output = tmp_path / "backup"
    manager.run(output)
    assert verify_backup(output) == []
    (output / "files/deployment.yaml").write_text("tampered")
    errors = verify_backup(output)
    assert any("checksum mismatch" in error for error in errors)


def test_backup_metadata_has_no_secret_values(tmp_path: Path) -> None:
    deployment, rendered, config_path = _minimal(tmp_path)
    manager = BackupManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        compose_file=rendered / "compose.yaml",
    )
    output = tmp_path / "backup"
    manager.run(output)
    for path in output.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "should-not-be-copied" not in text
            assert "keys: secret" not in text