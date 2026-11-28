"""Release state used for upgrade and rollback."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from private_ai_deployment_kit.errors import OperationError
from private_ai_deployment_kit.renderer import RenderedBundle, write_bundle
from private_ai_deployment_kit.schemas import DeploymentConfig


def default_state_root() -> Path:
    configured = os.environ.get("DEPLOY_KIT_STATE_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".local" / "state" / "private-ai-kit"


@dataclass(frozen=True)
class ReleaseInfo:
    path: Path
    manifest: dict[str, object]


class StateStore:
    """Maintain current/previous release pointers under a private state root."""

    def __init__(self, config: DeploymentConfig, root: Path | None = None) -> None:
        base = Path(root).expanduser() if root is not None else default_state_root()
        self.config = config
        self.root = base / config.metadata.name
        self.releases_dir = self.root / "releases"
        self.state_file = self.root / "state.json"

    def _ensure(self) -> None:
        self.releases_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.root.chmod(0o700)
            self.releases_dir.chmod(0o700)
        except OSError:  # pragma: no cover - platforms without POSIX modes
            pass

    def read_state(self) -> dict[str, object]:
        if not self.state_file.is_file():
            return {"current": None, "previous": None}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OperationError(f"cannot read release state {self.state_file}: {exc}") from exc
        if not isinstance(data, dict):
            raise OperationError(f"release state {self.state_file} is not a JSON object")
        return data

    def _release_path(self, relative: object, *, allow_external: bool = False) -> Path | None:
        if not isinstance(relative, str) or not relative:
            return None
        candidate_path = Path(relative)
        if candidate_path.is_absolute():
            if not allow_external:
                raise OperationError(
                    f"release state points outside the release directory: {relative}"
                )
            candidate = candidate_path.expanduser().resolve()
            if not candidate.is_dir():
                return None
            return candidate
        candidate = (self.root / relative).resolve()
        try:
            candidate.relative_to(self.releases_dir.resolve())
        except ValueError as exc:
            raise OperationError(f"release state points outside the state directory: {relative}") from exc
        return candidate

    def current_release(self) -> ReleaseInfo | None:
        state = self.read_state()
        path = self._release_path(state.get("current"))
        if path is None or not (path / "manifest.json").is_file():
            return None
        return ReleaseInfo(path=path, manifest=self._manifest(path))

    def previous_release(self) -> ReleaseInfo | None:
        state = self.read_state()
        path = self._release_path(state.get("previous"), allow_external=True)
        if path is None or not (path / "compose.yaml").is_file():
            return None
        return ReleaseInfo(path=path, manifest=self._optional_manifest(path))

    def _optional_manifest(self, path: Path) -> dict[str, object]:
        manifest = path / "manifest.json"
        if not manifest.is_file():
            return {}
        return self._manifest(path)

    def _manifest(self, path: Path) -> dict[str, object]:
        try:
            data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise OperationError(f"cannot read release manifest in {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise OperationError(f"release manifest in {path} is invalid")
        return data

    def create_release(self, bundle: RenderedBundle) -> Path:
        self._ensure()
        stamp = bundle.generated_at.replace("-", "").replace(":", "").replace("Z", "Z")
        base_name = f"{stamp}-{bundle.manifest_sha256[:8]}"
        final = self.releases_dir / base_name
        if final.exists():
            if (final / "manifest.json").is_file():
                existing = json.loads((final / "manifest.json").read_text(encoding="utf-8"))
                if existing.get("manifest_sha256") == bundle.manifest_sha256:
                    return final
            raise OperationError(
                f"release directory already exists with different content: {final}"
            )
        staging = Path(
            tempfile.mkdtemp(prefix=f".{base_name}.", dir=self.releases_dir)
        )
        try:
            write_bundle(bundle, staging)
            os.replace(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return final

    def promote(self, release: Path, *, previous_record: str | None = None) -> None:
        self._ensure()
        resolved = release.resolve()
        try:
            relative = resolved.relative_to(self.releases_dir.resolve())
        except ValueError as exc:
            raise OperationError(f"release is outside the release directory: {release}") from exc
        if not (resolved / "manifest.json").is_file():
            raise OperationError(f"release has no manifest: {release}")
        current_state = self.read_state()
        old_current = current_state.get("current")
        current_relative = (Path("releases") / relative).as_posix()
        previous: str | None
        previous_value = current_state.get("previous")
        if old_current == current_relative:
            previous = previous_value if isinstance(previous_value, str) else None
        elif isinstance(old_current, str) and old_current:
            previous = old_current
        elif previous_record:
            previous = previous_record
        else:
            previous = None
        state: dict[str, object] = {
            "current": current_relative,
            "previous": previous,
            "updated_at": _now_iso(),
        }
        _atomic_state_write(self.state_file, state)

    def clear_current(self) -> None:
        """Return to the unmanaged data_dir deployment after an external rollback."""

        self._ensure()
        state: dict[str, object] = {
            "current": None,
            "previous": None,
            "updated_at": _now_iso(),
        }
        _atomic_state_write(self.state_file, state)

    def record_failed_upgrade(self, release: Path, message: str) -> None:
        self._ensure()
        record: dict[str, object] = {
            "release": str(release),
            "failed_at": _now_iso(),
            "message": message,
        }
        _atomic_state_write(self.root / "last_failed_upgrade.json", record)

    def list_releases(self) -> list[Path]:
        if not self.releases_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.releases_dir.iterdir()
            if path.is_dir() and not path.name.startswith(".") and (path / "manifest.json").is_file()
        )

    def fallback_compose_file(self) -> Path | None:
        candidate = Path(self.config.spec.data_dir) / "deploy" / "compose.yaml"
        return candidate if candidate.is_file() else None

    def deployed_compose_file(self) -> Path | None:
        current = self.current_release()
        if current is not None:
            candidate = current.path / "compose.yaml"
            if candidate.is_file():
                return candidate
        return self.fallback_compose_file()


def _atomic_state_write(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _now_iso() -> str:
    from private_ai_deployment_kit.logging import utc_timestamp

    return utc_timestamp()