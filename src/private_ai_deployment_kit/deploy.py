"""Ansible-based deployment orchestration.

The manager renders a self-contained bundle and invokes the generated playbook.
Tests use dry-run mode and never invoke Ansible.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import build_bundle, write_bundle
from private_ai_deployment_kit.runner import CommandRunner, SubprocessRunner, command_exists
from private_ai_deployment_kit.state import default_state_root
from private_ai_deployment_kit.validation import ValidatedDeployment


@dataclass(frozen=True)
class DeployResult:
    success: bool
    dry_run: bool
    bundle_path: str
    command: list[str]
    message: str
    stdout: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "dry_run": self.dry_run,
            "bundle_path": self.bundle_path,
            "command": self.command,
            "message": self.message,
        }


class DeployManager:
    def __init__(
        self,
        deployment: ValidatedDeployment,
        *,
        runner: CommandRunner | None = None,
        state_root: Path | None = None,
    ) -> None:
        self.deployment = deployment
        self.runner = runner or SubprocessRunner()
        root = Path(state_root).expanduser() if state_root is not None else default_state_root()
        self.deployments_dir = root / deployment.config.metadata.name / "deployments"

    def _bundle_path(self, manifest_hash: str) -> Path:
        stamp = self.deployment.config.metadata.name
        return self.deployments_dir / f"{stamp}-{manifest_hash[:12]}"

    def run(
        self,
        *,
        dry_run: bool = False,
        inventory: Path | None = None,
    ) -> DeployResult:
        if inventory is not None:
            inventory_path = Path(inventory).expanduser()
            if not inventory_path.is_file():
                raise OperationError(f"inventory file not found: {inventory_path}")
        else:
            inventory_path = None

        bundle = build_bundle(self.deployment)
        bundle_path = self._bundle_path(bundle.manifest_sha256)
        ansible_dir = bundle_path / "ansible"
        playbook = ansible_dir / "playbook.yml"
        inventory_arg = str(inventory_path) if inventory_path is not None else "inventory.ini"
        command = ["ansible-playbook", "-i", inventory_arg, "playbook.yml"]
        preview = ["ansible-playbook", "-i", inventory_arg, str(playbook)]

        if dry_run:
            return DeployResult(
                success=True,
                dry_run=True,
                bundle_path=str(bundle_path),
                command=preview,
                message=(
                    "dry run only; no bundle was written and Ansible was not invoked. "
                    "The target would be prepared with the generated roles."
                ),
            )

        if not command_exists("ansible-playbook"):
            raise OperationError(
                "ansible-playbook is not installed on this machine",
                details=[
                    "install ansible-core >= 2.15 (for example: uv tool install ansible-core)",
                    "or run the generated playbook yourself after rendering",
                ],
            )
        env_file = Path(self.deployment.config.spec.secrets.env_file)
        if not env_file.is_file():
            raise OperationError(
                f"deployment env file not found: {env_file}",
                details=["create it on the target host from env/.env.example; never commit it"],
            )

        write_bundle(bundle, bundle_path)
        result = self.runner.run(
            command,
            cwd=ansible_dir,
            env={"ANSIBLE_CONFIG": str(ansible_dir / "ansible.cfg")},
            timeout=7200,
        )
        if not result.ok:
            raise OperationError(
                "Ansible deployment failed",
                details=[
                    (result.stderr or result.stdout or f"exit code {result.returncode}").strip()[-4000:],
                    f"rendered bundle retained at {bundle_path}",
                ],
            )
        return DeployResult(
            success=True,
            dry_run=False,
            bundle_path=str(bundle_path),
            command=command,
            message="Ansible deployment completed; the inference role waited for gateway health",
            stdout=(result.stdout or "").strip()[-4000:],
        )

    def cleanup(self, result: DeployResult) -> None:
        """Remove a successfully deployed staging bundle if requested."""

        if not result.dry_run:
            shutil.rmtree(result.bundle_path, ignore_errors=True)