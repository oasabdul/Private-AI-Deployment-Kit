"""Backups: PostgreSQL dump, rendered files, volume metadata, and checksums."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.logging import utc_timestamp
from private_ai_deployment_kit.runner import CommandRunner, SubprocessRunner
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.stack import StackPlan
from private_ai_deployment_kit.state import StateStore
from private_ai_deployment_kit.validation import ValidatedDeployment

EXCLUDED_SECRET_SUFFIXES = (".pem", ".key", ".crt")
EXCLUDED_SECRET_NAMES = {".env", "gateway_keys.yaml", "id_rsa", "id_ed25519"}


@dataclass(frozen=True)
class BackupSummary:
    output: Path
    dry_run: bool
    database_dumped: bool
    volume_count: int
    file_count: int = 0
    checksums_path: str | None = None
    rendered_source: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "output": str(self.output),
            "dry_run": self.dry_run,
            "database_dumped": self.database_dumped,
            "volume_count": self.volume_count,
            "file_count": self.file_count,
            "checksums": self.checksums_path,
            "rendered_source": self.rendered_source,
            "notes": list(self.notes),
        }


def _is_secret_path(path: Path, keys_file: str) -> bool:
    if path.name == keys_file:
        return True
    if path.name in EXCLUDED_SECRET_NAMES:
        return True
    if path.name.startswith(".env."):
        return path.name != ".env.example"
    return any(path.name.endswith(suffix) for suffix in EXCLUDED_SECRET_SUFFIXES)


def _copy_tree_filtered(source: Path, destination: Path, keys_file: str) -> int:
    copied = 0
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        if any(part in {".git", "__pycache__", ".pytest_cache"} for part in relative.parts):
            continue
        if _is_secret_path(path, keys_file):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied += 1
    return copied


def _checksum_files(root: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name == "checksums.sha256":
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append((digest, path.relative_to(root).as_posix()))
    return entries


class BackupManager:
    def __init__(
        self,
        deployment: ValidatedDeployment,
        *,
        config_path: Path | str,
        runner: CommandRunner | None = None,
        compose_file: Path | None = None,
        state_root: Path | None = None,
    ) -> None:
        self.deployment = deployment
        self.config: DeploymentConfig = deployment.config
        self.plan: StackPlan = deployment.plan
        self.config_path = Path(config_path).expanduser()
        self.runner = runner or SubprocessRunner()
        self.state = StateStore(self.config, root=state_root)
        self.compose_file = compose_file
        if self.compose_file is None:
            self.compose_file = self.state.deployed_compose_file()

    def _rendered_source(self) -> Path:
        if self.compose_file is not None:
            return Path(self.compose_file).parent
        current = self.state.current_release()
        if current is not None:
            return current.path
        raise OperationError(
            "no rendered deployment found to archive",
            details=[
                "deploy or render first, or run backup on the host where the stack is deployed"
            ],
        )

    def _needs_volumes(self) -> bool:
        return any(
            (
                self.plan.include_database,
                self.plan.include_redis,
                self.plan.include_prometheus,
                self.plan.include_grafana,
                self.plan.include_alertmanager,
                self.plan.include_caddy,
                any(model.source == "huggingface" for model in self.plan.models),
            )
        )

    def _volume_metadata(self) -> tuple[list[Any], list[str]]:
        names_result = self.runner.run(
            [
                "docker",
                "volume",
                "ls",
                "--filter",
                f"label=com.docker.compose.project={self.plan.project_name}",
                "--format",
                "{{.Name}}",
            ],
            timeout=30,
        )
        if not names_result.ok:
            raise OperationError(
                "cannot list Docker volumes",
                details=[names_result.detail or "docker volume ls failed"],
            )
        volume_names = [line.strip() for line in names_result.stdout.splitlines() if line.strip()]
        inspected: list[Any] = []
        for name in volume_names:
            result = self.runner.run(["docker", "volume", "inspect", name], timeout=30)
            if not result.ok:
                raise OperationError(
                    f"cannot inspect Docker volume {name}",
                    details=[result.detail or "docker volume inspect failed"],
                )
            try:
                payload = json.loads(result.stdout)
            except json.JSONDecodeError as exc:
                raise OperationError(f"docker volume inspect returned invalid JSON for {name}") from exc
            if isinstance(payload, list):
                inspected.extend(payload)
            else:
                inspected.append(payload)
        return inspected, volume_names

    def _compose_exec_args(self, command: list[str]) -> list[str]:
        args = ["docker", "compose"]
        env_file = Path(self.config.spec.secrets.env_file)
        if env_file.is_file():
            args.extend(["--env-file", str(env_file)])
        args.extend(
            ["-f", str(self.compose_file), "exec", "-T", "postgres", *command]
        )
        return args

    def run(self, output: Path | str, *, dry_run: bool = False) -> BackupSummary:
        destination = Path(output).expanduser()
        try:
            rendered_source: Path | None = self._rendered_source()
        except OperationError:
            if not dry_run:
                raise
            rendered_source = None
        notes = [
            "Model files are not copied by default; use model-artifact-manager.",
            "Restore PostgreSQL with: psql -U pai -d pai < database/pai.sql",
            "Named Docker volumes are recorded, not copied; use docker volume tooling for volume data.",
        ]
        if rendered_source is None:
            notes.append(
                "No rendered deployment was found; the actual backup requires a rendered bundle."
            )
        if dry_run:
            return BackupSummary(
                output=destination,
                dry_run=True,
                database_dumped=self.plan.include_database,
                volume_count=0,
                rendered_source=str(rendered_source) if rendered_source else None,
                notes=tuple(notes),
            )
        assert rendered_source is not None

        if destination.exists():
            if not destination.is_dir():
                raise OperationError(f"backup output is not a directory: {destination}")
            if any(destination.iterdir()):
                raise OperationError(
                    f"backup output directory is not empty: {destination}",
                    details=["choose a new directory; the kit never overwrites backups"],
                )
        else:
            destination.mkdir(parents=True, mode=0o700)

        database_dumped = False
        volume_names: list[str] = []
        try:
            files_dir = destination / "files"
            files_dir.mkdir(parents=True, exist_ok=True)
            if not self.config_path.is_file():
                raise OperationError(f"configuration file to archive not found: {self.config_path}")
            shutil.copy2(self.config_path, files_dir / "deployment.yaml")
            rendered_target = files_dir / "rendered"
            rendered_target.mkdir(parents=True, exist_ok=True)
            _copy_tree_filtered(
                rendered_source,
                rendered_target,
                self.config.spec.secrets.keys_file,
            )

            if self.plan.include_database:
                if self.compose_file is None:
                    raise OperationError(
                        "cannot dump PostgreSQL: rendered compose file not found"
                    )
                dump_result = self.runner.run(
                    self._compose_exec_args(
                        ["pg_dump", "-U", "pai", "-d", "pai", "--no-owner", "--no-privileges"]
                    ),
                    timeout=1800,
                )
                if not dump_result.ok or not dump_result.stdout.strip():
                    raise OperationError(
                        "PostgreSQL dump failed",
                        details=[dump_result.detail or "pg_dump produced no output"],
                    )
                database_dir = destination / "database"
                database_dir.mkdir(parents=True, exist_ok=True)
                dump_path = database_dir / "pai.sql"
                dump_path.write_text(dump_result.stdout, encoding="utf-8")
                database_dumped = True

            inspected: list[Any] = []
            if self._needs_volumes():
                inspected, volume_names = self._volume_metadata()
            volumes_path = destination / "volumes.json"
            volumes_path.write_text(
                json.dumps(inspected, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )

            rendered_manifest = rendered_source / "manifest.json"
            if rendered_manifest.is_file():
                try:
                    manifest_sha = json.loads(
                        rendered_manifest.read_text(encoding="utf-8")
                    ).get("manifest_sha256")
                except (OSError, json.JSONDecodeError):
                    manifest_sha = None
            else:
                manifest_sha = None

            metadata = {
                "apiVersion": "pai/v1",
                "kind": "BackupMetadata",
                "created_at": utc_timestamp(),
                "config_name": self.config.metadata.name,
                "profile": self.deployment.profile.name,
                "config_sha256": self.deployment.config_sha256,
                "rendered_manifest_sha256": manifest_sha,
                "rendered_source": str(rendered_source),
                "database": {
                    "dumped": database_dumped,
                    "file": "database/pai.sql" if database_dumped else None,
                    "format": "plain SQL",
                },
                "volumes": volume_names,
                "model_files_included": False,
                "notes": notes,
            }
            (destination / "metadata.json").write_text(
                json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )

            checksums = _checksum_files(destination)
            checksum_lines = [f"{digest}  {relative}\n" for digest, relative in checksums]
            (destination / "checksums.sha256").write_text(
                "".join(checksum_lines), encoding="utf-8"
            )
            file_count = len(checksums)
        except BaseException:
            shutil.rmtree(destination, ignore_errors=True)
            raise

        return BackupSummary(
            output=destination,
            dry_run=False,
            database_dumped=database_dumped,
            volume_count=len(volume_names),
            file_count=file_count,
            checksums_path=str(destination / "checksums.sha256"),
            rendered_source=str(rendered_source),
            notes=tuple(notes),
        )


def verify_backup(root: Path | str) -> list[str]:
    backup_root = Path(root).expanduser()
    checksum_path = backup_root / "checksums.sha256"
    if not checksum_path.is_file():
        return [f"checksums file not found: {checksum_path}"]
    errors: list[str] = []
    for line in checksum_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, separator, relative = line.partition("  ")
        if not separator:
            errors.append(f"invalid checksum line: {line!r}")
            continue
        path = backup_root / relative
        if not path.is_file():
            errors.append(f"missing backup file: {relative}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            errors.append(f"checksum mismatch: {relative}")
    return errors