"""Upgrade orchestration with pre-upgrade backup and automatic rollback."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from private_ai_deployment_kit.backup import BackupManager, BackupSummary
from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.health import HealthChecker
from private_ai_deployment_kit.logging import utc_timestamp
from private_ai_deployment_kit.renderer import build_bundle
from private_ai_deployment_kit.runner import CommandRunner, SubprocessRunner
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.state import ReleaseInfo, StateStore
from private_ai_deployment_kit.validation import ValidatedDeployment

HealthFactory = Callable[[Path], Any]


@dataclass(frozen=True)
class UpgradeResult:
    success: bool
    dry_run: bool
    previous_release: str | None
    new_release: str | None
    backup_path: str | None
    rolled_back: bool
    health_status: str | None
    steps: tuple[str, ...]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "dry_run": self.dry_run,
            "previous_release": self.previous_release,
            "new_release": self.new_release,
            "backup_path": self.backup_path,
            "rolled_back": self.rolled_back,
            "health_status": self.health_status,
            "steps": list(self.steps),
            "message": self.message,
        }


def _timestamp_slug() -> str:
    return utc_timestamp().replace("-", "").replace(":", "").replace("Z", "Z")


def _unique_backup_path(base: Path) -> Path:
    stamp = _timestamp_slug()
    candidate = base / f"pre-upgrade-{stamp}"
    counter = 1
    while candidate.exists():
        candidate = base / f"pre-upgrade-{stamp}-{counter}"
        counter += 1
    return candidate


class UpgradeManager:
    def __init__(
        self,
        deployment: ValidatedDeployment,
        *,
        config_path: Path | str,
        runner: CommandRunner | None = None,
        state_root: Path | None = None,
        health_factory: HealthFactory | None = None,
    ) -> None:
        self.deployment = deployment
        self.config: DeploymentConfig = deployment.config
        self.config_path = Path(config_path).expanduser()
        self.runner = runner or SubprocessRunner()
        self.state = StateStore(self.config, root=state_root)

        def default_health(compose_file: Path) -> Any:
            return HealthChecker(
                self.deployment,
                runner=self.runner,
                compose_file=compose_file,
                state_root=None,
            )

        self.health_factory: HealthFactory = health_factory or default_health

    def _compose_args(self, compose_file: Path, *arguments: str) -> list[str]:
        env_file = self.config.spec.secrets.env_file
        return [
            "docker",
            "compose",
            "--env-file",
            env_file,
            "-f",
            str(compose_file),
            *arguments,
        ]

    def _require_env_file(self) -> None:
        env_file = Path(self.config.spec.secrets.env_file)
        if not env_file.is_file():
            raise OperationError(
                f"deployment env file not found: {env_file}",
                details=[
                    "create it from env/.env.example with mode 0600 before upgrading",
                    "the kit never fabricates secret files",
                ],
            )

    def _previous(self) -> ReleaseInfo | None:
        current = self.state.current_release()
        if current is not None:
            return current
        fallback = self.state.fallback_compose_file()
        if fallback is None:
            return None
        return ReleaseInfo(path=fallback.parent, manifest={})

    def _backup(
        self,
        previous: ReleaseInfo,
        backup_dir: Path | None,
        *,
        skip_backup: bool,
    ) -> BackupSummary | None:
        if skip_backup:
            return None
        base = backup_dir.expanduser() if backup_dir is not None else self.state.root / "backups"
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = _unique_backup_path(base)
        manager = BackupManager(
            self.deployment,
            config_path=self.config_path,
            runner=self.runner,
            compose_file=previous.path / "compose.yaml",
        )
        return manager.run(destination)

    def _health(self, compose_file: Path) -> tuple[str, str | None]:
        checker = self.health_factory(compose_file)
        report = checker.run()
        status = report.overall_status
        return status, None if status == "ok" else f"health status: {status}"

    def _rollback_to_previous(self, previous: ReleaseInfo) -> tuple[bool, str]:
        previous_compose = previous.path / "compose.yaml"
        if not previous_compose.is_file():
            return False, f"previous compose file is missing: {previous_compose}"
        result = self.runner.run(
            self._compose_args(previous_compose, "up", "-d", "--wait", "--wait-timeout", "300", "--remove-orphans"),
            timeout=900,
        )
        if not result.ok:
            return False, result.detail or f"compose up failed with exit code {result.returncode}"
        try:
            status, _ = self._health(previous_compose)
        except Exception as exc:  # health must not hide a rollback
            return True, f"previous release started but health evaluation failed: {exc}"
        if status != "ok":
            return True, f"previous release started but health is {status}"
        return True, "previous release restored and healthy"

    def run(
        self,
        *,
        dry_run: bool = False,
        skip_backup: bool = False,
        backup_dir: Path | None = None,
    ) -> UpgradeResult:
        previous = self._previous()
        bundle = build_bundle(self.deployment)
        steps: list[str] = []

        previous_path = str(previous.path) if previous is not None else None
        planned_backup = None
        if not skip_backup and previous is not None:
            base = (
                backup_dir.expanduser()
                if backup_dir is not None
                else self.state.root / "backups"
            )
            planned_backup = str(_unique_backup_path(base))
        steps.append(
            f"previous release: {previous_path or 'not found (actual upgrade will abort)'}"
        )
        steps.append(
            "pre-upgrade backup: "
            + ("skipped" if skip_backup else (planned_backup or "not possible without previous release"))
        )
        if previous is not None:
            steps.append(
                "pull images: "
                + " ".join(self._compose_args(previous.path / "compose.yaml", "pull"))
            )
            steps.append(
                "start release: docker compose ... up -d --wait --wait-timeout 300"
            )
            steps.append("run health checks; rollback to previous release on failure")
            steps.append("promote new release in local state")
        else:
            steps.append("no previous release: upgrade requires a deployed stack")

        if dry_run:
            return UpgradeResult(
                success=previous is not None,
                dry_run=True,
                previous_release=previous_path,
                new_release=None,
                backup_path=planned_backup,
                rolled_back=False,
                health_status=None,
                steps=tuple(steps),
                message=(
                    "dry run only; no backup, render, pull, or container changes were made"
                    if previous is not None
                    else "dry run only; upgrade would abort because no previous release exists"
                ),
            )

        if previous is None:
            raise OperationError(
                "upgrade requires a previous rendered release for rollback",
                details=[
                    "deploy with `private-ai-kit deploy` first, or render into data_dir/deploy",
                    "run `private-ai-kit upgrade --dry-run` to inspect the plan",
                ],
            )
        self._require_env_file()

        backup_summary = self._backup(previous, backup_dir, skip_backup=skip_backup)
        if backup_summary is not None:
            steps.append(f"backup written to {backup_summary.output}")

        new_release: Path | None = None
        stack_changed = False
        try:
            new_release = self.state.create_release(bundle)
            steps.append(f"rendered new release at {new_release}")
            new_compose = new_release / "compose.yaml"

            pull = self.runner.run(
                self._compose_args(new_compose, "pull"),
                timeout=3600,
            )
            if not pull.ok:
                raise OperationError(
                    "image pull failed; the running release was not changed",
                    details=[pull.detail or f"exit code {pull.returncode}"],
                )
            steps.append("images pulled")

            stack_changed = True
            up = self.runner.run(
                self._compose_args(
                    new_compose,
                    "up",
                    "-d",
                    "--wait",
                    "--wait-timeout",
                    "300",
                    "--remove-orphans",
                ),
                timeout=900,
            )
            if not up.ok:
                raise OperationError(
                    "new release failed to start",
                    details=[up.detail or f"exit code {up.returncode}"],
                )
            steps.append("new release started")

            status, health_detail = self._health(new_compose)
            if status != "ok":
                raise OperationError(
                    "new release failed health checks", details=[health_detail or status]
                )
            steps.append(f"health checks passed ({status})")

            self.state.promote(new_release, previous_record=str(previous.path))
            steps.append("release promoted")
        except OperationError as exc:
            if new_release is not None:
                self.state.record_failed_upgrade(new_release, exc.message)
            if not stack_changed:
                raise OperationError(
                    f"{exc.message}; the running release was not changed",
                    details=[
                        *exc.details,
                        f"backup path: {backup_summary.output if backup_summary else 'none'}",
                    ],
                ) from exc
            rolled_back, rollback_detail = self._rollback_to_previous(previous)
            steps.append(f"rollback: {rollback_detail}")
            if not rolled_back:
                raise OperationError(
                    f"{exc.message}; rollback also failed",
                    details=[
                        *exc.details,
                        rollback_detail,
                        f"backup path: {backup_summary.output if backup_summary else 'none'}",
                        "the backup was not automatically restored; inspect the stack manually",
                    ],
                ) from exc
            raise OperationError(
                f"{exc.message}; rolled back to the previous release",
                details=[
                    *exc.details,
                    rollback_detail,
                    f"backup path: {backup_summary.output if backup_summary else 'none'}",
                    "database data was not automatically restored; see docs/upgrade-rollback.md",
                ],
            ) from exc
        except Exception as exc:
            if new_release is not None:
                self.state.record_failed_upgrade(new_release, str(exc))
            if not stack_changed:
                raise OperationError(
                    f"upgrade failed unexpectedly: {exc}",
                    details=[f"backup path: {backup_summary.output if backup_summary else 'none'}"],
                ) from exc
            rolled_back, rollback_detail = self._rollback_to_previous(previous)
            steps.append(f"rollback: {rollback_detail}")
            raise OperationError(
                f"upgrade failed unexpectedly: {exc}",
                details=[
                    rollback_detail,
                    f"backup path: {backup_summary.output if backup_summary else 'none'}",
                ],
            ) from exc

        return UpgradeResult(
            success=True,
            dry_run=False,
            previous_release=previous_path,
            new_release=str(new_release),
            backup_path=str(backup_summary.output) if backup_summary else None,
            rolled_back=False,
            health_status="ok",
            steps=tuple(steps),
            message="upgrade completed; previous release retained for rollback",
        )

    def rollback(self, *, dry_run: bool = False) -> UpgradeResult:
        current = self.state.current_release()
        previous = self.state.previous_release()
        if previous is None:
            raise OperationError(
                "no previous release is recorded; nothing to roll back to",
                details=[
                    "the state file records previous releases after a successful upgrade",
                    "manual rollback requires the prior rendered directory",
                ],
            )
        compose_file = previous.path / "compose.yaml"
        command = " ".join(
            self._compose_args(
                compose_file, "up", "-d", "--wait", "--wait-timeout", "300", "--remove-orphans"
            )
        )
        if dry_run:
            return UpgradeResult(
                success=True,
                dry_run=True,
                previous_release=str(current.path) if current else None,
                new_release=str(previous.path),
                backup_path=None,
                rolled_back=False,
                health_status=None,
                steps=(
                    f"current release: {current.path if current else 'unknown'}",
                    f"target release: {previous.path}",
                    f"command: {command}",
                    "run health checks, then promote the target release",
                    "named volumes are reused; no volumes or data are deleted",
                ),
                message="dry run only; no containers were changed",
            )

        self._require_env_file()
        result = self.runner.run(
            self._compose_args(
                compose_file, "up", "-d", "--wait", "--wait-timeout", "300", "--remove-orphans"
            ),
            timeout=900,
        )
        if not result.ok:
            raise OperationError(
                "rollback compose up failed",
                details=[result.detail or f"exit code {result.returncode}"],
            )
        status, detail = self._health(compose_file)
        if status != "ok":
            raise OperationError(
                "rollback started but health checks failed",
                details=[detail or status, "current release pointer was not changed"],
            )
        releases_dir = self.state.releases_dir.resolve()
        target_inside_state = previous.path.resolve().is_relative_to(releases_dir)
        if target_inside_state:
            self.state.promote(previous.path)
            pointer_message = "release pointer updated; the previous release is retained for redo"
        else:
            self.state.clear_current()
            pointer_message = (
                "external previous release restored; local release pointer cleared so "
                "the data_dir fallback is used"
            )
        return UpgradeResult(
            success=True,
            dry_run=False,
            previous_release=str(current.path) if current else None,
            new_release=str(previous.path),
            backup_path=None,
            rolled_back=True,
            health_status=status,
            steps=(
                f"rolled back to {previous.path}",
                "health checks passed",
                pointer_message,
            ),
            message="rollback completed; data volumes were not modified",
        )