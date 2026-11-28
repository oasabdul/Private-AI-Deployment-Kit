"""Subprocess runner abstraction used by health, backup, and upgrade."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def detail(self) -> str:
        text = (self.stderr or self.stdout).strip()
        return text


class CommandRunner(Protocol):
    def run(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 300.0,
        input_text: str | None = None,
    ) -> CommandResult: ...


class SubprocessRunner:
    """Run commands without a shell, capturing output.

    Expected operational failures are converted into results so callers can
    produce a structured health report or a clean error message.
    """

    def run(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 300.0,
        input_text: str | None = None,
    ) -> CommandResult:
        command = tuple(str(part) for part in args)
        merged_env = dict(os.environ)
        if env:
            merged_env.update(env)
        try:
            completed = subprocess.run(
                command,
                cwd=cwd,
                env=merged_env,
                capture_output=True,
                text=True,
                timeout=timeout,
                input=input_text,
                check=False,
            )
            return CommandResult(
                args=command,
                returncode=completed.returncode,
                stdout=completed.stdout or "",
                stderr=completed.stderr or "",
            )
        except FileNotFoundError:
            return CommandResult(
                args=command,
                returncode=127,
                stderr=f"command not found: {command[0]}",
            )
        except PermissionError:
            return CommandResult(
                args=command,
                returncode=126,
                stderr=f"permission denied executing: {command[0]}",
            )
        except subprocess.TimeoutExpired:
            return CommandResult(
                args=command,
                returncode=124,
                stderr=f"command timed out after {timeout:g}s: {' '.join(command)}",
            )


def command_exists(executable: str) -> bool:
    from shutil import which

    return which(executable) is not None