"""Read-only status collection: state, containers, health, and JSON output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import private_ai_deployment_kit.status as status_module
from private_ai_deployment_kit.cli import app
from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.renderer import build_bundle
from private_ai_deployment_kit.runner import CommandResult
from private_ai_deployment_kit.state import StateStore
from private_ai_deployment_kit.status import StatusInspector
from tests.conftest import example_data, write_config
from tests.support import FakeRunner

runner = CliRunner()


def _deployment(tmp_path: Path, profile: str = "minimal"):
    data = example_data(profile)
    data["spec"]["data_dir"] = str(tmp_path / "data")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(data, env={})
    config_path = write_config(tmp_path, data)
    return deployment, config_path


def _seed_release(
    monkeypatch: pytest.MonkeyPatch,
    deployment,
    state_root: Path,
) -> Path:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
    store = StateStore(deployment.config, root=state_root)
    release = store.create_release(build_bundle(deployment))
    store.promote(release)
    return release


def _container(
    service: str,
    *,
    state: str = "running",
    health: str | None = "healthy",
    exit_code: int = 0,
) -> dict[str, object]:
    return {
        "Name": f"pai-local-gpu-{service}-1",
        "Service": service,
        "State": state,
        "Health": health or "",
        "Status": state,
        "ExitCode": exit_code,
    }


def _docker_runner(
    services: list[dict[str, object]] | None = None,
    *,
    docker_available: bool = True,
    ps_error: str | None = None,
) -> FakeRunner:
    def handler(args: tuple[str, ...]) -> CommandResult:
        if args[:2] == ("docker", "--version"):
            if not docker_available:
                return CommandResult(args=args, returncode=127, stderr="command not found: docker")
            return CommandResult(
                args=args,
                returncode=0,
                stdout="Docker version 27.0.0, build test",
            )
        if "ps" in args:
            if ps_error is not None:
                return CommandResult(args=args, returncode=1, stderr=ps_error)
            return CommandResult(
                args=args,
                returncode=0,
                stdout=json.dumps(services or []),
            )
        return CommandResult(args=args, returncode=1, stderr="unexpected command")

    return FakeRunner(handler)


def test_missing_state_is_reported_without_writing(
    tmp_path: Path,
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    runner = _docker_runner()
    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.state.recorded is False
    assert report.state.current is None
    assert report.state.previous is None
    assert report.state.compose_file is None
    assert report.state.compose_source == "missing"
    assert report.expected_services == ("gateway", "runtime")
    assert report.services == ()
    assert report.health.status == "unknown"
    assert "not found" in report.health.detail
    assert not state_root.exists()
    assert [call for call in runner.calls if "ps" in call] == []


def test_running_services_are_healthy_and_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    release = _seed_release(monkeypatch, deployment, state_root)
    state_file = state_root / deployment.config.metadata.name / "state.json"
    before = state_file.read_bytes()
    runner = _docker_runner(
        [_container("gateway"), _container("runtime")]
    )

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.state.recorded is True
    assert report.state.compose_source == "current_release"
    assert report.state.compose_file == release / "compose.yaml"
    assert report.state.current is not None
    assert report.state.current.path == release
    assert report.state.current.verified is True
    assert report.state.current.file_count > 0
    assert report.state.current.manifest_sha256 is not None
    assert len(report.state.current.manifest_sha256) == 64
    assert report.docker.available is True
    assert "27.0.0" in (report.docker.version or "")
    assert [service.service for service in report.services] == ["gateway", "runtime"]
    assert all(service.state == "running" for service in report.services)
    assert report.health.status == "ok"
    assert report.health.running == 2
    assert report.health.healthy == 2
    assert report.health.missing_services == ()
    assert state_file.read_bytes() == before
    for call in runner.calls:
        assert call[0] == "docker"
        assert not {"up", "down", "pull", "start", "stop", "rm", "create"} & set(call)


def test_stopped_services_are_degraded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(
        [
            _container("gateway", state="exited", health=None, exit_code=1),
            _container("runtime", state="exited", health=None, exit_code=0),
        ]
    )

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.health.status == "error"
    assert report.health.running == 0
    assert report.health.stopped == 2
    assert "gateway: exited (exit 1)" in report.health.detail
    assert "runtime: exited" in report.health.detail


def test_mixed_services_report_unhealthy_and_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(
        [
            _container("gateway", state="running", health="healthy"),
            _container("runtime", state="running", health="unhealthy"),
        ]
    )

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.health.status == "error"
    assert report.health.unhealthy == 1
    assert "runtime: unhealthy" in report.health.detail


def test_expected_service_missing_is_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner([_container("gateway")])

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.health.status == "warning"
    assert report.health.missing_services == ("runtime",)
    assert "runtime: missing" in report.health.detail


def test_docker_unavailable_is_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(docker_available=False)

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.docker.available is False
    assert report.docker.version is None
    assert "command not found" in report.docker.detail
    assert report.services == ()
    assert report.health.status == "unknown"
    assert "docker is not available" in report.health.detail
    assert [call for call in runner.calls if "ps" in call] == []
    assert len(runner.calls) == 1


def test_compose_ps_failure_is_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(ps_error="Cannot connect to the Docker daemon")

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.docker.available is True
    assert report.docker.compose_detail == "Cannot connect to the Docker daemon"
    assert report.health.status == "unknown"
    assert "cannot read container state" in report.health.detail


def test_line_delimited_compose_ps_output_is_parsed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path)
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    services = [_container("gateway"), _container("runtime")]
    lines = "\n\n".join(json.dumps(service) for service in services) + "\n"

    def handler(args: tuple[str, ...]) -> CommandResult:
        if args[:2] == ("docker", "--version"):
            return CommandResult(args=args, returncode=0, stdout="Docker version 27.0.0")
        if "ps" in args:
            return CommandResult(args=args, returncode=0, stdout=lines)
        return CommandResult(args=args, returncode=1, stderr="unexpected command")

    report = StatusInspector(
        deployment, runner=FakeRunner(handler), state_root=state_root
    ).run()

    assert [service.service for service in report.services] == ["gateway", "runtime"]
    assert report.health.status == "ok"
    assert report.health.detail == "2 running, 2 healthy"


def test_one_shot_migrations_that_exit_zero_are_healthy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path, "private-api")
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(
        [
            _container("gateway"),
            _container("metering"),
            _container("metering-migrate", state="exited", health=None, exit_code=0),
            _container("postgres"),
            _container("redis"),
            _container("security"),
            _container("security-migrate", state="exited", health=None, exit_code=0),
        ]
    )

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.health.status == "ok"
    assert report.health.stopped == 2
    migrations = [service for service in report.services if service.one_shot]
    assert [service.service for service in migrations] == [
        "metering-migrate",
        "security-migrate",
    ]
    assert all(service.health is None for service in migrations)


def test_failed_migration_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    deployment, _ = _deployment(tmp_path, "private-api")
    state_root = tmp_path / "state"
    _seed_release(monkeypatch, deployment, state_root)
    runner = _docker_runner(
        [
            _container("gateway"),
            _container("metering"),
            _container("metering-migrate", state="exited", health=None, exit_code=1),
            _container("postgres"),
            _container("redis"),
            _container("security"),
            _container("security-migrate", state="exited", health=None, exit_code=0),
        ]
    )

    report = StatusInspector(deployment, runner=runner, state_root=state_root).run()

    assert report.health.status == "error"
    assert "metering-migrate: exited (exit 1)" in report.health.detail


def test_status_json_is_deterministic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, config = _deployment(tmp_path)
    monkeypatch.setattr(status_module, "SubprocessRunner", lambda: _docker_runner())
    env = {"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")}

    first = runner.invoke(app, ["status", "--config", str(config), "--json"], env=env)
    second = runner.invoke(app, ["status", "--config", str(config), "--json"], env=env)

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert first.stdout == second.stdout
    payload = json.loads(first.stdout)
    assert payload["config"] == "local-gpu"
    assert payload["profile"] == "minimal"
    assert payload["state"]["recorded"] is False
    assert payload["expected_services"] == ["gateway", "runtime"]
    assert payload["docker"]["available"] is True
    assert payload["services"] == []
    assert payload["health"]["status"] == "unknown"
    assert payload["warnings"] == []


def test_status_human_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, config = _deployment(tmp_path)
    monkeypatch.setattr(status_module, "SubprocessRunner", lambda: _docker_runner())
    result = runner.invoke(
        app,
        ["status", "--config", str(config)],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )

    assert result.exit_code == 0, result.output
    assert "profile" in result.output
    assert "not recorded" in result.output
    assert "expected services: gateway, runtime" in result.output
    assert "health:" in result.output


def test_status_timeout_is_forwarded_to_docker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, config = _deployment(tmp_path)
    docker = _docker_runner()
    monkeypatch.setattr(status_module, "SubprocessRunner", lambda: docker)

    result = runner.invoke(
        app,
        ["status", "--config", str(config), "--timeout", "2.5"],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )

    assert result.exit_code == 0, result.output
    assert docker.timeouts == [2.5]


@pytest.mark.parametrize("timeout", ["0", "-1", "121"])
def test_status_rejects_invalid_timeout(tmp_path: Path, timeout: str) -> None:
    _, config = _deployment(tmp_path)

    result = runner.invoke(
        app,
        ["status", "--config", str(config), "--timeout", timeout],
        env={"DEPLOY_KIT_STATE_DIR": str(tmp_path / "state")},
    )

    assert result.exit_code == 3
    combined = f"{result.stdout}\n{result.stderr}\n{result.output}"
    assert "--timeout must be greater than 0 and at most 120 seconds" in combined

