"""Upgrade dry-run, backup ordering, rollback, and volume-safety tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import build_bundle
from private_ai_deployment_kit.runner import CommandResult
from private_ai_deployment_kit.state import StateStore
from private_ai_deployment_kit.upgrade import UpgradeManager
from tests.conftest import example_data, write_config
from tests.support import FakeRunner, write_env_file


def _deployment(tmp_path: Path):
    data = example_data("minimal")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    env_file = write_env_file(tmp_path / "pai.env", deployment)
    config_path = write_config(tmp_path, data)
    return deployment, config_path, env_file


def _seed_previous(monkeypatch: pytest.MonkeyPatch, deployment, state_root: Path) -> Path:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
    store = StateStore(deployment.config, root=state_root)
    release = store.create_release(build_bundle(deployment))
    store.promote(release)
    return release


def _up_runner(*, fail_new: bool = False, fail_pull: bool = False, previous: Path) -> FakeRunner:
    def handler(args: tuple[str, ...]) -> CommandResult:
        if "pull" in args:
            if fail_pull:
                return CommandResult(args=args, returncode=1, stderr="pull failed")
            return CommandResult(args=args, returncode=0)
        if "up" in args:
            compose_arg = args[args.index("-f") + 1] if "-f" in args else ""
            if fail_new and "releases" in compose_arg and str(previous) not in compose_arg:
                return CommandResult(args=args, returncode=1, stderr="new stack failed")
            return CommandResult(args=args, returncode=0)
        return CommandResult(args=args, returncode=0)

    return FakeRunner(handler)


def _ok_health(_compose: Path):
    return SimpleNamespace(run=lambda: SimpleNamespace(overall_status="ok"))


def _health_fails_for_new(previous: Path):
    def factory(compose: Path):
        status = "ok" if previous in compose.parents or compose.parent == previous else "error"
        return SimpleNamespace(run=lambda: SimpleNamespace(overall_status=status))

    return factory


def test_dry_run_does_not_execute_or_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = FakeRunner()
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    result = manager.run(dry_run=True)
    assert result.success is True
    assert result.dry_run is True
    assert result.previous_release == str(previous)
    assert runner.calls == []
    assert not (state_root / deployment.config.metadata.name / "backups").exists()
    assert "dry run" in result.message


def test_upgrade_success_promotes_and_backs_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    result = manager.run()
    assert result.success is True
    assert result.rolled_back is False
    assert result.health_status == "ok"
    assert result.backup_path is not None
    backup = Path(result.backup_path)
    assert (backup / "metadata.json").is_file()
    assert (backup / "checksums.sha256").is_file()
    assert any("pull" in call for call in runner.calls)
    assert any("up" in call for call in runner.calls)
    store = StateStore(deployment.config, root=state_root)
    current = store.current_release()
    assert current is not None
    assert current.path != previous
    assert store.previous_release().path == previous  # type: ignore[union-attr]


def test_dry_run_without_previous_still_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        state_root=tmp_path / "state",
        health_factory=_ok_health,
    )
    result = manager.run(dry_run=True)
    assert result.success is False
    assert "would abort" in result.message


def test_upgrade_without_previous_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        state_root=tmp_path / "state",
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError, match="previous rendered release"):
        manager.run()


def test_up_failure_rolls_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(fail_new=True, previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError, match="rolled back") as exc:
        manager.run()
    assert any(str(previous) in part for call in runner.calls for part in call)
    assert not any("down" in call or "--volumes" in call for call in runner.calls)
    store = StateStore(deployment.config, root=state_root)
    assert store.current_release().path == previous  # type: ignore[union-attr]
    assert "database data was not automatically restored" in " ".join(exc.value.details)


def test_health_failure_rolls_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_health_fails_for_new(previous),
    )
    with pytest.raises(OperationError, match="health"):
        manager.run()
    assert not any("down" in call or "--volumes" in call for call in runner.calls)
    assert StateStore(deployment.config, root=state_root).current_release().path == previous  # type: ignore[union-attr]


def test_pull_failure_does_not_touch_running_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(fail_pull=True, previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError, match="running release was not changed"):
        manager.run()
    assert not any("up" in call for call in runner.calls)
    assert StateStore(deployment.config, root=state_root).current_release().path == previous  # type: ignore[union-attr]


def test_skip_backup_creates_no_backup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=_up_runner(previous=previous),
        state_root=state_root,
        health_factory=_ok_health,
    )
    result = manager.run(skip_backup=True)
    assert result.backup_path is None
    assert not (state_root / deployment.config.metadata.name / "backups").exists()


def test_backup_failure_aborts_before_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=tmp_path / "missing-config.yaml",
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError, match="configuration file"):
        manager.run()
    assert runner.calls == []


def test_rollback_dry_run_and_apply(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    runner = _up_runner(previous=previous)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=runner,
        state_root=state_root,
        health_factory=_ok_health,
    )
    manager.run()
    calls_after_upgrade = len(runner.calls)
    dry = manager.rollback(dry_run=True)
    assert dry.dry_run is True
    assert len(runner.calls) == calls_after_upgrade
    result = manager.rollback()
    assert result.rolled_back is True
    assert result.health_status == "ok"
    assert any(str(previous) in part for call in runner.calls for part in call)
    current = StateStore(deployment.config, root=state_root).current_release()
    assert current is not None
    assert current.path == previous


def test_rollback_without_previous_raises(tmp_path: Path) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    store = StateStore(deployment.config, root=state_root)
    release = store.create_release(build_bundle(deployment))
    store.promote(release)
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=FakeRunner(),
        state_root=state_root,
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError, match="no previous release"):
        manager.rollback()


def test_upgrade_state_records_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, config_path, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    previous = _seed_previous(monkeypatch, deployment, state_root)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=_up_runner(fail_new=True, previous=previous),
        state_root=state_root,
        health_factory=_ok_health,
    )
    with pytest.raises(OperationError):
        manager.run()
    record = state_root / deployment.config.metadata.name / "last_failed_upgrade.json"
    assert record.is_file()
    data = json.loads(record.read_text())
    assert "failed_at" in data


def test_first_upgrade_can_use_data_dir_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = example_data("minimal")
    data["spec"]["data_dir"] = str(tmp_path / "data")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    write_env_file(tmp_path / "pai.env", deployment)
    config_path = write_config(tmp_path, data)
    fallback = tmp_path / "data" / "deploy"
    fallback.mkdir(parents=True)
    (fallback / "compose.yaml").write_text("name: pai-local-gpu\nservices: {}\n")
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1800000000")
    state_root = tmp_path / "state"
    manager = UpgradeManager(
        deployment,
        config_path=config_path,
        runner=_up_runner(previous=fallback),
        state_root=state_root,
        health_factory=_ok_health,
    )
    result = manager.run()
    assert result.success is True
    store = StateStore(deployment.config, root=state_root)
    previous = store.previous_release()
    assert previous is not None
    assert previous.path == fallback
    rollback = manager.rollback()
    assert rollback.rolled_back is True
    assert store.current_release() is None