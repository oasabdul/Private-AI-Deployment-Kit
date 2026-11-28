"""Structured logging helpers shared by CLI operations."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any

SERVICE_NAME = "private-ai-deployment-kit"
LOG_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def utc_timestamp() -> str:
    """Return an RFC 3339 UTC timestamp with second precision."""

    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class JsonFormatter(logging.Formatter):
    """Format records as the JSON Lines contract used across the collection."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": utc_timestamp(),
            "level": record.levelname.lower(),
            "service": SERVICE_NAME,
            "version": _version(),
            "message": record.getMessage(),
        }
        for key in ("request_id", "tenant_id", "model", "event_id", "node_id", "error_type"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _version() -> str:
    try:
        from private_ai_deployment_kit import __version__

        return __version__
    except Exception:  # pragma: no cover - defensive during import cycles
        return "unknown"


def configure_logging() -> None:
    """Configure stderr logging from PAI_LOG_LEVEL and PAI_LOG_FORMAT."""

    level_name = os.environ.get("PAI_LOG_LEVEL", "warning").lower()
    level = LOG_LEVELS.get(level_name, logging.WARNING)
    log_format = os.environ.get("PAI_LOG_FORMAT", "text").lower()

    handler = logging.StreamHandler(sys.stderr)
    if log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str = SERVICE_NAME) -> logging.Logger:
    return logging.getLogger(name)