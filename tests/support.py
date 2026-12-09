"""Shared test helpers: fake runner and local HTTP mock server."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from private_ai_deployment_kit.runner import CommandResult


class FakeRunner:
    """Command runner that never touches Docker, Docker Compose, or Ansible."""

    def __init__(self, handler: Callable[[tuple[str, ...]], CommandResult] | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.handler = handler or (lambda args: CommandResult(args=args, returncode=0))
        self.envs: list[dict[str, str] | None] = []
        self.timeouts: list[float] = []

    def run(
        self,
        args: Any,
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 300.0,
        input_text: str | None = None,
    ) -> CommandResult:
        command = tuple(str(part) for part in args)
        self.calls.append(command)
        self.envs.append(env)
        self.timeouts.append(timeout)
        return self.handler(command)


def fixed_result(
    *,
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> Callable[[tuple[str, ...]], CommandResult]:
    def handler(args: tuple[str, ...]) -> CommandResult:
        return CommandResult(args=args, returncode=returncode, stdout=stdout, stderr=stderr)

    return handler


def scripted_runner(
    rules: list[tuple[Callable[[tuple[str, ...]], bool], CommandResult]],
) -> FakeRunner:
    """Fake runner that returns the first matching scripted result."""

    def handler(args: tuple[str, ...]) -> CommandResult:
        for predicate, result in rules:
            if predicate(args):
                return result
        return CommandResult(args=args, returncode=0)

    return FakeRunner(handler)


@dataclass
class Route:
    status: int = 200
    body: str = '{"status": "ok"}'
    content_type: str = "application/json"
    delay: float = 0.0


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        routes: dict[str, Route] = self.server.routes  # type: ignore[attr-defined]
        route = routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
            return
        if route.delay:
            time.sleep(route.delay)
        self.send_response(route.status)
        self.send_header("Content-Type", route.content_type)
        self.end_headers()
        self.wfile.write(route.body.encode("utf-8"))

    def log_message(self, format: str, *args: object) -> None:
        return


class MockHTTPServer:
    """Small threaded HTTP server for health-check tests."""

    def __init__(self, routes: dict[str, Route]) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.routes = routes  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> MockHTTPServer:
        self.thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def free_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def compose_env(deployment: Any) -> dict[str, str]:
    values = {
        "PAI_LOG_LEVEL": "info",
        "PAI_LOG_FORMAT": "json",
        "DEPLOY_KIT_SECRETS_DIR": "/tmp/pai-test-secrets",
    }
    for name in deployment.secret_names:
        values[name] = "placeholder-not-a-secret"
    return values


def write_env_file(path: Path, deployment: Any) -> Path:
    path.write_text(
        "".join(f"{key}={value}\n" for key, value in sorted(compose_env(deployment).items())),
        encoding="utf-8",
    )
    return path