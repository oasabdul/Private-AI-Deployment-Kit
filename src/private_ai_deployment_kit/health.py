"""Health checks with structured results and exit-code semantics."""

from __future__ import annotations

import socket
import ssl
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from private_ai_deployment_kit import __version__
from private_ai_deployment_kit.logging import utc_timestamp
from private_ai_deployment_kit.runner import CommandResult, CommandRunner, SubprocessRunner
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.stack import (
    METERING_PORT,
    SECURITY_PORT,
    StackPlan,
)
from private_ai_deployment_kit.state import StateStore
from private_ai_deployment_kit.validation import ValidatedDeployment

Status = Literal["ok", "warning", "error", "unknown"]

STATUS_EXIT_CODE = 2


@dataclass(frozen=True)
class CheckResult:
    name: str
    kind: str
    status: Status
    detail: str
    latency_ms: int | None = None
    target: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "detail": self.detail,
            "measurement": "measured",
        }
        if self.latency_ms is not None:
            result["latency_ms"] = self.latency_ms
        if self.target is not None:
            result["target"] = self.target
        return result


@dataclass(frozen=True)
class HealthReport:
    config_name: str
    profile: str
    checks: tuple[CheckResult, ...]
    checked_at: str = field(default_factory=utc_timestamp)

    @property
    def overall_status(self) -> Status:
        statuses = {check.status for check in self.checks}
        if "error" in statuses:
            return "error"
        if "warning" in statuses:
            return "warning"
        if "unknown" in statuses:
            return "unknown"
        return "ok"

    @property
    def exit_code(self) -> int:
        return 0 if self.overall_status == "ok" else STATUS_EXIT_CODE

    def summary(self) -> dict[str, int]:
        counts = Counter(check.status for check in self.checks)
        return {
            "total": len(self.checks),
            "ok": counts.get("ok", 0),
            "warning": counts.get("warning", 0),
            "error": counts.get("error", 0),
            "unknown": counts.get("unknown", 0),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.overall_status,
            "service": "private-ai-deployment-kit",
            "version": __version__,
            "config": self.config_name,
            "profile": self.profile,
            "checked_at": self.checked_at,
            "checks": [check.to_dict() for check in self.checks],
            "summary": self.summary(),
        }


def _clean_detail(text: str, limit: int = 500) -> str:
    cleaned = " ".join(text.split())
    return cleaned[:limit] + ("…" if len(cleaned) > limit else "")


def _http_check(
    client: httpx.Client,
    *,
    name: str,
    url: str,
    timeout: float,
    expect_json: bool = False,
    require_status_ok: bool = False,
    expect_models: bool = False,
) -> CheckResult:
    started = time.monotonic()
    try:
        response = client.get(url, timeout=timeout)
    except httpx.TimeoutException:
        return CheckResult(name, "http", "error", f"timed out after {timeout:g}s", target=url)
    except httpx.ConnectError as exc:
        return CheckResult(
            name, "http", "error", _clean_detail(f"connection refused or unreachable: {exc}"), target=url
        )
    except httpx.HTTPError as exc:
        return CheckResult(name, "http", "error", _clean_detail(f"request failed: {exc}"), target=url)
    latency = int((time.monotonic() - started) * 1000)

    if response.status_code != 200:
        return CheckResult(
            name,
            "http",
            "error",
            f"HTTP {response.status_code}",
            latency_ms=latency,
            target=url,
        )

    if expect_models:
        try:
            payload = response.json()
        except ValueError:
            return CheckResult(
                name, "http", "warning", "HTTP 200 but models response is not JSON", latency, url
            )
        models = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            return CheckResult(
                name, "http", "warning", "models response has no data list", latency, url
            )
        if not models:
            return CheckResult(
                name, "http", "warning", "models endpoint returned an empty list", latency, url
            )
        return CheckResult(
            name, "http", "ok", f"HTTP 200, {len(models)} model(s)", latency, url
        )

    if expect_json:
        try:
            payload = response.json()
        except ValueError:
            return CheckResult(
                name, "http", "warning", "HTTP 200 but response is not JSON", latency, url
            )
        if require_status_ok:
            body_status = payload.get("status") if isinstance(payload, dict) else None
            if body_status != "ok":
                return CheckResult(
                    name,
                    "http",
                    "warning",
                    f"HTTP 200 but body status is {body_status!r}",
                    latency,
                    url,
                )
        return CheckResult(name, "http", "ok", "HTTP 200", latency, url)

    return CheckResult(name, "http", "ok", "HTTP 200", latency, url)


def evaluate_certificate_expiry(
    expires_at: datetime,
    *,
    now: datetime | None = None,
    warning_days: int = 30,
) -> tuple[Status, str]:
    """Evaluate certificate expiry as a pure function for testing."""

    reference = now or datetime.now(UTC)
    seconds = (expires_at - reference).total_seconds()
    days = seconds / 86400
    if seconds <= 0:
        return "error", f"certificate expired {abs(days):.1f} days ago"
    if days < warning_days:
        return "warning", f"certificate expires in {days:.1f} days"
    return "ok", f"certificate expires in {days:.1f} days"


def _tls_check(public_url: str, timeout: float) -> CheckResult:
    parsed = urlsplit(public_url)
    if parsed.scheme != "https" or not parsed.hostname:
        return CheckResult(
            "tls_certificate",
            "tls",
            "unknown",
            "public_url is not an https URL with a host",
            target=public_url,
        )
    host = parsed.hostname
    port = parsed.port or 443
    started = time.monotonic()
    try:
        context = ssl.create_default_context()
        with socket.create_connection(
            (host, port), timeout=timeout
        ) as raw, context.wrap_socket(raw, server_hostname=host) as secure:
            certificate = secure.getpeercert()
        not_after = certificate.get("notAfter") if isinstance(certificate, dict) else None
        if not isinstance(not_after, str):
            return CheckResult(
                "tls_certificate", "tls", "unknown", "certificate has no notAfter value", target=public_url
            )
        expires_at = datetime.fromtimestamp(
            ssl.cert_time_to_seconds(not_after), UTC
        )
    except (OSError, ssl.SSLError, ValueError) as exc:
        return CheckResult(
            "tls_certificate",
            "tls",
            "error",
            _clean_detail(f"TLS validation failed: {exc}"),
            target=public_url,
        )
    latency = int((time.monotonic() - started) * 1000)
    status, detail = evaluate_certificate_expiry(expires_at)
    return CheckResult("tls_certificate", "tls", status, detail, latency, public_url)


class HealthChecker:
    def __init__(
        self,
        deployment: ValidatedDeployment,
        *,
        runner: CommandRunner | None = None,
        client: httpx.Client | None = None,
        timeout: float = 5.0,
        compose_file: Path | None = None,
        check_tls: bool = False,
        state_root: Path | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        self.deployment = deployment
        self.config: DeploymentConfig = deployment.config
        self.plan: StackPlan = deployment.plan
        self.runner = runner or SubprocessRunner()
        self._client = client
        self.timeout = timeout
        if compose_file is None:
            store = StateStore(self.config, root=state_root)
            compose_file = store.deployed_compose_file()
        self.compose_file: Path | None = compose_file
        self.check_tls = check_tls

    def _compose_exec(self, service: str, command: list[str]) -> CommandResult:
        args = ["docker", "compose"]
        env_file = Path(self.config.spec.secrets.env_file)
        if env_file.is_file():
            args.extend(["--env-file", str(env_file)])
        args.extend(["-f", str(self.compose_file), "exec", "-T", service, *command])
        return self.runner.run(args, timeout=max(10.0, self.timeout))

    def run(self) -> HealthReport:
        checks: list[CheckResult] = []
        own_client = self._client is None
        client = self._client or httpx.Client(follow_redirects=False)
        try:
            gateway_url = f"http://127.0.0.1:{self.config.spec.gateway.port}"
            checks.append(
                _http_check(
                    client,
                    name="gateway_health",
                    url=f"{gateway_url}/health",
                    timeout=self.timeout,
                    expect_json=True,
                    require_status_ok=True,
                )
            )
            checks.append(
                _http_check(
                    client,
                    name="gateway_ready",
                    url=f"{gateway_url}/ready",
                    timeout=self.timeout,
                    expect_json=True,
                    require_status_ok=True,
                )
            )
            for model in self.plan.models:
                runtime_url = f"http://127.0.0.1:{model.port}"
                checks.append(
                    _http_check(
                        client,
                        name=f"runtime_{model.alias}_health",
                        url=f"{runtime_url}/health",
                        timeout=self.timeout,
                        expect_json=True,
                        require_status_ok=True,
                    )
                )
                checks.append(
                    _http_check(
                        client,
                        name=f"runtime_{model.alias}_models",
                        url=f"{runtime_url}/v1/models",
                        timeout=self.timeout,
                        expect_models=True,
                    )
                )
            if self.plan.include_metering:
                checks.append(
                    _http_check(
                        client,
                        name="metering_health",
                        url=f"http://127.0.0.1:{METERING_PORT}/health",
                        timeout=self.timeout,
                        expect_json=True,
                        require_status_ok=True,
                    )
                )
            if self.plan.include_security:
                checks.append(
                    _http_check(
                        client,
                        name="security_health",
                        url=f"http://127.0.0.1:{SECURITY_PORT}/health",
                        timeout=self.timeout,
                        expect_json=True,
                        require_status_ok=True,
                    )
                )
            if self.plan.include_prometheus:
                checks.append(
                    _http_check(
                        client,
                        name="prometheus_health",
                        url=(
                            "http://127.0.0.1:"
                            f"{self.config.spec.observability.prometheus_port}/-/healthy"
                        ),
                        timeout=self.timeout,
                    )
                )
            if self.plan.include_grafana:
                checks.append(
                    _http_check(
                        client,
                        name="grafana_health",
                        url=(
                            "http://127.0.0.1:"
                            f"{self.config.spec.observability.grafana_port}/api/health"
                        ),
                        timeout=self.timeout,
                    )
                )
            if self.plan.include_database:
                checks.append(
                    self._docker_check(
                        service="postgres",
                        name="postgres",
                        command=["pg_isready", "-U", "pai", "-d", "pai"],
                    )
                )
            if self.plan.include_redis:
                checks.append(
                    self._docker_check(
                        service="redis",
                        name="redis",
                        command=["redis-cli", "ping"],
                        expect_stdout="PONG",
                    )
                )
            if self.check_tls:
                checks.append(_tls_check(self.config.spec.gateway.public_url, self.timeout))
        finally:
            if own_client:
                client.close()
        return HealthReport(
            config_name=self.config.metadata.name,
            profile=self.deployment.profile.name,
            checks=tuple(checks),
        )

    def _docker_check(
        self,
        *,
        service: str,
        name: str,
        command: list[str],
        expect_stdout: str | None = None,
    ) -> CheckResult:
        if self.compose_file is None:
            return CheckResult(
                name,
                "docker",
                "unknown",
                "rendered compose file not found; deploy first or set DEPLOY_KIT_STATE_DIR",
            )
        result = self._compose_exec(service, command)
        if result.returncode == 0:
            output = result.stdout.strip()
            if expect_stdout is not None and output != expect_stdout:
                return CheckResult(
                    name,
                    "docker",
                    "error",
                    f"unexpected output: {_clean_detail(output or result.stderr)}",
                )
            return CheckResult(name, "docker", "ok", output or "command succeeded")
        detail = result.detail or f"exit code {result.returncode}"
        return CheckResult(name, "docker", "error", _clean_detail(detail))