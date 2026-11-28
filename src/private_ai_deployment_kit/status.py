"""Read-only deployment status reporting.

Status is intentionally observation-only: it reads the recorded release state,
the rendered compose file, and Docker Compose container state. It never starts,
stops, pulls, or writes anything. The concise health summary is derived from
Compose container health; use ``health`` for live endpoint and database probes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from private_ai_deployment_kit.health import Status
from private_ai_deployment_kit.renderer import verify_manifest
from private_ai_deployment_kit.runner import CommandRunner, SubprocessRunner
from private_ai_deployment_kit.state import StateStore
from private_ai_deployment_kit.validation import ValidatedDeployment

ComposeSource = Literal["current_release", "data_dir_fallback", "missing"]


@dataclass(frozen=True)
class BundleStatus:
    path: Path
    manifest_sha256: str | None
    generated_at: str | None
    profile: str | None
    file_count: int
    verified: bool
    problems: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "manifest_sha256": self.manifest_sha256,
            "generated_at": self.generated_at,
            "profile": self.profile,
            "file_count": self.file_count,
            "verified": self.verified,
            "problems": list(self.problems),
        }


@dataclass(frozen=True)
class StateStatus:
    root: Path
    state_file: Path
    recorded: bool
    current: BundleStatus | None
    previous: Path | None
    compose_file: Path | None
    compose_source: ComposeSource

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "state_file": str(self.state_file),
            "recorded": self.recorded,
            "current": self.current.to_dict() if self.current is not None else None,
            "previous": str(self.previous) if self.previous is not None else None,
            "compose_file": str(self.compose_file) if self.compose_file is not None else None,
            "compose_source": self.compose_source,
        }


@dataclass(frozen=True)
class DockerStatus:
    available: bool
    version: str | None
    detail: str
    compose_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "version": self.version,
            "detail": self.detail,
            "compose_detail": self.compose_detail,
        }


@dataclass(frozen=True)
class ContainerStatus:
    service: str
    container: str | None
    state: str
    health: str | None
    status: str
    exit_code: int | None
    one_shot: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "service": self.service,
            "container": self.container,
            "state": self.state,
            "health": self.health,
            "status": self.status,
            "exit_code": self.exit_code,
            "one_shot": self.one_shot,
        }


@dataclass(frozen=True)
class HealthSummary:
    status: Status
    total: int
    running: int
    stopped: int
    healthy: int
    unhealthy: int
    starting: int
    missing_services: tuple[str, ...]
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "total": self.total,
            "running": self.running,
            "stopped": self.stopped,
            "healthy": self.healthy,
            "unhealthy": self.unhealthy,
            "starting": self.starting,
            "missing_services": list(self.missing_services),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class StatusReport:
    config_name: str
    profile: str
    project_name: str
    state: StateStatus
    expected_services: tuple[str, ...]
    docker: DockerStatus
    services: tuple[ContainerStatus, ...]
    health: HealthSummary
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "config": self.config_name,
            "profile": self.profile,
            "project_name": self.project_name,
            "state": self.state.to_dict(),
            "expected_services": list(self.expected_services),
            "docker": self.docker.to_dict(),
            "services": [service.to_dict() for service in self.services],
            "health": self.health.to_dict(),
            "warnings": list(self.warnings),
        }


def _clean_detail(text: str, limit: int = 300) -> str:
    cleaned = " ".join(text.split())
    return cleaned[:limit] + ("…" if len(cleaned) > limit else "")


def _bundle_status(release_path: Path, manifest: dict[str, object]) -> BundleStatus:
    file_entries = manifest.get("files")
    file_count = len(file_entries) if isinstance(file_entries, dict) else 0
    problems = tuple(verify_manifest(release_path))
    return BundleStatus(
        path=release_path,
        manifest_sha256=_optional_string(manifest.get("manifest_sha256")),
        generated_at=_optional_string(manifest.get("generated_at")),
        profile=_optional_string(manifest.get("profile")),
        file_count=file_count,
        verified=not problems,
        problems=problems,
    )


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse_compose_ps(output: str) -> list[dict[str, Any]]:
    text = output.strip()
    if not text:
        return []
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]

    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        entry = line.strip()
        if not entry:
            continue
        try:
            item = json.loads(entry)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid compose ps JSON: {_clean_detail(entry)}") from exc
        if isinstance(item, dict):
            items.append(item)
    return items


def _container_status(item: dict[str, Any]) -> ContainerStatus | None:
    service = item.get("Service") or item.get("service")
    if not isinstance(service, str) or not service.strip():
        return None
    service_name = service.strip()
    state_value = item.get("State") or item.get("state") or "unknown"
    state = str(state_value).strip().lower() or "unknown"
    health_value = item.get("Health") or item.get("health")
    health = str(health_value).strip().lower() if health_value else None
    status_value = item.get("Status") or item.get("status") or ""
    container_value = item.get("Name") or item.get("name")
    exit_value = item.get("ExitCode", item.get("exit_code"))
    exit_code: int | None
    if isinstance(exit_value, int):
        exit_code = exit_value
    elif isinstance(exit_value, str) and exit_value.strip().lstrip("-").isdigit():
        exit_code = int(exit_value)
    else:
        exit_code = None
    return ContainerStatus(
        service=service_name,
        container=container_value if isinstance(container_value, str) else None,
        state=state,
        health=health,
        status=str(status_value).strip(),
        exit_code=exit_code,
        one_shot=service_name.endswith("-migrate"),
    )


def _service_health(container: ContainerStatus) -> Status:
    if container.one_shot:
        if container.state in {"exited", "stopped", "dead"}:
            return "ok" if container.exit_code == 0 else "error"
        if container.state == "running":
            return "warning"
        return "unknown"
    if container.state != "running":
        if container.state in {"exited", "dead", "stopped"}:
            return "error"
        return "warning"
    if container.health == "unhealthy":
        return "error"
    if container.health == "starting":
        return "warning"
    return "ok"


def _service_problem(container: ContainerStatus) -> str:
    if container.one_shot:
        if container.state in {"exited", "stopped", "dead"}:
            code = "" if container.exit_code is None else f" (exit {container.exit_code})"
            return f"{container.service}: exited{code}"
        return f"{container.service}: {container.state}"
    if container.state != "running":
        code = "" if container.exit_code in {None, 0} else f" (exit {container.exit_code})"
        return f"{container.service}: {container.state}{code}"
    if container.health:
        return f"{container.service}: {container.health}"
    return f"{container.service}: {container.state}"


def _summary(
    services: tuple[ContainerStatus, ...],
    expected: tuple[str, ...],
    *,
    docker_available: bool,
    compose_file: Path | None,
    compose_detail: str | None,
) -> HealthSummary:
    running = sum(1 for service in services if service.state == "running")
    stopped = sum(1 for service in services if service.state in {"exited", "stopped", "dead"})
    healthy = sum(1 for service in services if service.health == "healthy")
    unhealthy = sum(1 for service in services if service.health == "unhealthy")
    starting = sum(1 for service in services if service.health == "starting")

    def summary(
        status: Status,
        *,
        missing: tuple[str, ...] = (),
        detail: str,
    ) -> HealthSummary:
        return HealthSummary(
            status=status,
            total=len(services),
            running=running,
            stopped=stopped,
            healthy=healthy,
            unhealthy=unhealthy,
            starting=starting,
            missing_services=missing,
            detail=detail,
        )

    if not docker_available:
        return summary("unknown", detail="docker is not available; container state is unknown")
    if compose_file is None:
        return summary(
            "unknown",
            missing=expected,
            detail=(
                "rendered compose file not found; deploy first or set DEPLOY_KIT_STATE_DIR"
            ),
        )
    if compose_detail is not None:
        return summary(
            "unknown",
            missing=expected,
            detail=f"cannot read container state: {_clean_detail(compose_detail)}",
        )
    if not services:
        return summary(
            "unknown",
            missing=expected,
            detail="no containers found; the stack is not running",
        )

    by_service = {service.service: service for service in services}
    missing = tuple(name for name in expected if name not in by_service)
    statuses: list[Status] = []
    problems: list[str] = []
    for name in expected:
        container = by_service.get(name)
        if container is None:
            statuses.append("warning")
            problems.append(f"{name}: missing")
            continue
        service_status = _service_health(container)
        statuses.append(service_status)
        if service_status != "ok":
            problems.append(_service_problem(container))

    if "error" in statuses:
        status: Status = "error"
    elif "warning" in statuses:
        status = "warning"
    elif "unknown" in statuses:
        status = "unknown"
    else:
        status = "ok"

    detail = "; ".join(problems)
    if not detail:
        detail = f"{running} running, {healthy} healthy"
        if stopped:
            detail += f", {stopped} stopped"
    return summary(status, missing=missing, detail=detail)


class StatusInspector:
    """Collect a read-only snapshot of a deployment."""

    def __init__(
        self,
        deployment: ValidatedDeployment,
        *,
        runner: CommandRunner | None = None,
        state_root: Path | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.deployment = deployment
        self.config = deployment.config
        self.plan = deployment.plan
        self.runner = runner or SubprocessRunner()
        self.state = StateStore(self.config, root=state_root)
        self.timeout = timeout

    def _state_status(self) -> StateStatus:
        recorded = self.state.state_file.is_file()
        current = self.state.current_release()
        previous_release = self.state.previous_release()
        previous = previous_release.path if previous_release is not None else None

        compose_file: Path | None = None
        source: ComposeSource = "missing"
        if current is not None:
            candidate = current.path / "compose.yaml"
            if candidate.is_file():
                compose_file = candidate
                source = "current_release"
        if compose_file is None:
            fallback = self.state.fallback_compose_file()
            if fallback is not None:
                compose_file = fallback
                source = "data_dir_fallback"

        bundle = (
            _bundle_status(current.path, current.manifest)
            if current is not None
            else None
        )
        return StateStatus(
            root=self.state.root,
            state_file=self.state.state_file,
            recorded=recorded,
            current=bundle,
            previous=previous,
            compose_file=compose_file,
            compose_source=source,
        )

    def _docker_status(self) -> DockerStatus:
        result = self.runner.run(["docker", "--version"], timeout=self.timeout)
        if not result.ok:
            detail = result.detail or f"docker exited with code {result.returncode}"
            return DockerStatus(
                available=False,
                version=None,
                detail=_clean_detail(detail),
            )
        version = result.stdout.strip() or result.stderr.strip() or "available"
        return DockerStatus(available=True, version=version, detail="docker CLI is available")

    def _compose_ps(self, compose_file: Path) -> tuple[tuple[ContainerStatus, ...], str | None]:
        args = ["docker", "compose"]
        env_file = Path(self.config.spec.secrets.env_file)
        if env_file.is_file():
            args.extend(["--env-file", str(env_file)])
        args.extend(["-f", str(compose_file), "ps", "--format", "json"])
        result = self.runner.run(args, timeout=max(10.0, self.timeout))
        if not result.ok:
            detail = result.detail or f"docker compose ps exited with code {result.returncode}"
            return (), _clean_detail(detail)
        try:
            items = _parse_compose_ps(result.stdout)
        except ValueError as exc:
            return (), str(exc)
        services = tuple(
            sorted(
                (status for item in items if (status := _container_status(item)) is not None),
                key=lambda status: (status.service, status.container or ""),
            )
        )
        return services, None

    def run(self) -> StatusReport:
        state = self._state_status()
        expected = tuple(sorted(self.plan.service_names()))
        docker = self._docker_status()
        services: tuple[ContainerStatus, ...] = ()
        compose_detail: str | None = None
        if docker.available and state.compose_file is not None:
            services, compose_detail = self._compose_ps(state.compose_file)
        docker = DockerStatus(
            available=docker.available,
            version=docker.version,
            detail=docker.detail,
            compose_detail=compose_detail,
        )
        health = _summary(
            services,
            expected,
            docker_available=docker.available,
            compose_file=state.compose_file,
            compose_detail=compose_detail,
        )
        return StatusReport(
            config_name=self.config.metadata.name,
            profile=self.deployment.profile.name,
            project_name=self.plan.project_name,
            state=state,
            expected_services=expected,
            docker=docker,
            services=services,
            health=health,
            warnings=tuple(self.deployment.warnings),
        )
