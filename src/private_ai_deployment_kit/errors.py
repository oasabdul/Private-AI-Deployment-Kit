"""Error types and exit-code mapping for the deployment kit."""

from __future__ import annotations

from collections.abc import Sequence


class KitError(Exception):
    """Base class for expected, user-facing failures."""

    exit_code = 1
    error_type = "operation_error"
    code = "operation_failed"

    def __init__(self, message: str, *, details: Sequence[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = list(details or [])

    def __str__(self) -> str:
        if self.details:
            return f"{self.message}: {'; '.join(self.details)}"
        return self.message

    def as_dict(self) -> dict[str, object]:
        error: dict[str, object] = {
            "type": self.error_type,
            "code": self.code,
            "message": self.message,
        }
        if self.details:
            error["details"] = self.details
        return {"error": error}


class ConfigError(KitError):
    """The configuration is missing, malformed, or semantically invalid."""

    exit_code = 3
    error_type = "invalid_config_error"
    code = "config_invalid"


class UnsupportedError(KitError):
    """The requested profile, environment, or feature is not supported."""

    exit_code = 4
    error_type = "unsupported_error"
    code = "unsupported_profile"


class OperationError(KitError):
    """A deploy, backup, upgrade, or other operation failed."""

    exit_code = 1
    error_type = "operation_error"
    code = "operation_failed"


class HealthError(KitError):
    """Health checks completed but the stack is not healthy."""

    exit_code = 2
    error_type = "health_error"
    code = "health_degraded"