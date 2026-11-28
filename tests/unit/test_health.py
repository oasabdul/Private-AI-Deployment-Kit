"""Health checks against local mock HTTP endpoints and fake Docker commands."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from private_ai_deployment_kit.cli import app
from private_ai_deployment_kit.config import parse_deployment
from private_ai_deployment_kit.health import HealthChecker, evaluate_certificate_expiry
from private_ai_deployment_kit.runner import CommandResult
from tests.conftest import example_data, write_config
from tests.support import FakeRunner, MockHTTPServer, Route, free_port

NOW = datetime(2026, 11, 28, tzinfo=UTC)


def _minimal_with_ports(gateway_port: int, runtime_port: int):
    data = example_data("minimal")
    data["spec"]["gateway"]["port"] = gateway_port
    data["spec"]["runtime"]["port"] = runtime_port
    return data


def _gateway_server(*, ready_status: int = 200, health_status: int = 200, delay: float = 0.0) -> MockHTTPServer:
    return MockHTTPServer(
        {
            "/health": Route(
                status=health_status,
                body=json.dumps({"status": "ok"}),
                delay=delay,
            ),
            "/ready": Route(
                status=ready_status,
                body=json.dumps({"status": "ok" if ready_status == 200 else "waiting"}),
            ),
        }
    )


def _runtime_server() -> MockHTTPServer:
    return MockHTTPServer(
        {
            "/health": Route(body=json.dumps({"status": "ok"})),
            "/v1/models": Route(
                body=json.dumps({"object": "list", "data": [{"id": "chat"}]})
            ),
        }
    )


def test_all_checks_ok(tmp_path: Path) -> None:
    with _gateway_server() as gateway, _runtime_server() as runtime:
        data = _minimal_with_ports(gateway.port, runtime.port)
        deployment = parse_deployment(data, env={})
        report = HealthChecker(deployment, timeout=2).run()
    assert report.overall_status == "ok"
    assert report.exit_code == 0
    names = {check.name for check in report.checks}
    assert {"gateway_health", "gateway_ready", "runtime_chat_health", "runtime_chat_models"} == names
    assert all(check.status == "ok" for check in report.checks)


def test_json_output_and_exit_code(tmp_path: Path) -> None:
    with _gateway_server() as gateway, _runtime_server() as runtime:
        data = _minimal_with_ports(gateway.port, runtime.port)
        config_path = write_config(tmp_path, data)
        result = CliRunner().invoke(
            app,
            ["health", "--config", str(config_path), "--json", "--timeout", "2"],
        )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["profile"] == "minimal"
    assert payload["summary"]["total"] == 4
    assert all(check["status"] == "ok" for check in payload["checks"])


def test_readiness_failure_is_degraded(tmp_path: Path) -> None:
    with _gateway_server(ready_status=503) as gateway, _runtime_server() as runtime:
        deployment = parse_deployment(_minimal_with_ports(gateway.port, runtime.port), env={})
        report = HealthChecker(deployment, timeout=2).run()
    assert report.overall_status == "error"
    assert report.exit_code == 2
    ready = next(check for check in report.checks if check.name == "gateway_ready")
    assert ready.status == "error"
    assert "503" in ready.detail


def test_non_ok_body_is_warning() -> None:
    routes = {
        "/health": Route(body=json.dumps({"status": "starting"})),
        "/ready": Route(body=json.dumps({"status": "ok"})),
    }
    with MockHTTPServer(routes) as gateway, _runtime_server() as runtime:
        deployment = parse_deployment(_minimal_with_ports(gateway.port, runtime.port), env={})
        report = HealthChecker(deployment, timeout=2).run()
    assert report.overall_status == "warning"
    gateway_health = next(check for check in report.checks if check.name == "gateway_health")
    assert gateway_health.status == "warning"
    assert "starting" in gateway_health.detail


def test_timeout_reported() -> None:
    with _gateway_server(delay=0.4) as gateway, _runtime_server() as runtime:
        deployment = parse_deployment(_minimal_with_ports(gateway.port, runtime.port), env={})
        report = HealthChecker(deployment, timeout=0.1).run()
    assert report.overall_status == "error"
    timed_out = [check for check in report.checks if "timed out" in check.detail]
    assert timed_out
    assert all(check.status == "error" for check in timed_out)


def test_connection_refused_reported() -> None:
    gateway_port = free_port()
    runtime_port = free_port()
    deployment = parse_deployment(_minimal_with_ports(gateway_port, runtime_port), env={})
    report = HealthChecker(deployment, timeout=0.5).run()
    assert report.overall_status == "error"
    assert any("connection refused or unreachable" in check.detail for check in report.checks)
    assert report.exit_code == 2


def test_health_timeout_cli_validation(tmp_path: Path) -> None:
    config_path = write_config(tmp_path, example_data("minimal"))
    result = CliRunner().invoke(
        app, ["health", "--config", str(config_path), "--timeout", "0"]
    )
    assert result.exit_code == 3
    assert "timeout" in result.output.lower()


def test_empty_model_list_is_warning() -> None:
    routes = {
        "/health": Route(body=json.dumps({"status": "ok"})),
        "/v1/models": Route(body=json.dumps({"data": []})),
    }
    with _gateway_server() as gateway, MockHTTPServer(routes) as runtime:
        deployment = parse_deployment(_minimal_with_ports(gateway.port, runtime.port), env={})
        report = HealthChecker(deployment, timeout=2).run()
    models = next(check for check in report.checks if check.name.endswith("_models"))
    assert models.status == "warning"
    assert report.overall_status == "warning"


def test_certificate_expiry_pure_function() -> None:
    status, _ = evaluate_certificate_expiry(NOW - timedelta(days=1), now=NOW)
    assert status == "error"
    status, detail = evaluate_certificate_expiry(NOW + timedelta(days=10), now=NOW)
    assert status == "warning"
    assert "10.0 days" in detail
    status, _ = evaluate_certificate_expiry(NOW + timedelta(days=90), now=NOW)
    assert status == "ok"


def _private_api_deployment(tmp_path: Path):
    data = example_data("private-api")
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    return parse_deployment(data, env={})


def _http_mock_client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "chat"}]})
        return httpx.Response(200, json={"status": "ok"})

    return httpx.Client(transport=httpx.MockTransport(handler))


def _docker_runner(*, postgres_ok: bool = True, redis_ok: bool = True) -> FakeRunner:
    def handler(args: tuple[str, ...]) -> CommandResult:
        if "pg_isready" in args:
            return CommandResult(
                args=args,
                returncode=0 if postgres_ok else 1,
                stdout="accepting connections" if postgres_ok else "",
                stderr="" if postgres_ok else "no response",
            )
        if "redis-cli" in args:
            return CommandResult(
                args=args,
                returncode=0 if redis_ok else 1,
                stdout="PONG" if redis_ok else "",
                stderr="" if redis_ok else "NOAUTH",
            )
        return CommandResult(args=args, returncode=1, stderr="unexpected command")

    return FakeRunner(handler)


def test_docker_checks_with_fake_runner(tmp_path: Path) -> None:
    deployment = _private_api_deployment(tmp_path)
    compose = tmp_path / "compose.yaml"
    compose.write_text("name: test\nservices: {}\n")
    runner = _docker_runner()
    checker = HealthChecker(
        deployment,
        client=_http_mock_client(),
        runner=runner,
        compose_file=compose,
        timeout=2,
    )
    report = checker.run()
    assert report.overall_status == "ok"
    assert {check.name for check in report.checks} >= {"postgres", "redis"}
    assert all(check.status == "ok" for check in report.checks if check.kind == "docker")
    assert any("pg_isready" in call for call in runner.calls)
    assert any("redis-cli" in call for call in runner.calls)


def test_docker_check_failure_is_error(tmp_path: Path) -> None:
    deployment = _private_api_deployment(tmp_path)
    checker = HealthChecker(
        deployment,
        client=_http_mock_client(),
        runner=_docker_runner(postgres_ok=False, redis_ok=False),
        compose_file=tmp_path / "compose.yaml",
        timeout=2,
    )
    report = checker.run()
    assert report.overall_status == "error"
    docker_checks = [check for check in report.checks if check.kind == "docker"]
    assert docker_checks
    assert all(check.status == "error" for check in docker_checks)


def test_docker_check_unknown_without_compose(tmp_path: Path) -> None:
    deployment = _private_api_deployment(tmp_path)
    checker = HealthChecker(
        deployment,
        client=_http_mock_client(),
        runner=_docker_runner(),
        timeout=2,
        state_root=tmp_path / "state",
    )
    report = checker.run()
    docker_checks = [check for check in report.checks if check.kind == "docker"]
    assert docker_checks
    assert all(check.status == "unknown" for check in docker_checks)
    assert report.overall_status == "unknown"
    assert report.exit_code == 2


def test_health_rejects_zero_timeout() -> None:
    data = copy.deepcopy(example_data("minimal"))
    deployment = parse_deployment(data, env={})
    with pytest.raises(ValueError, match="timeout"):
        HealthChecker(deployment, timeout=0)