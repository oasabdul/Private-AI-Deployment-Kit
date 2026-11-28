"""Configuration loading, environment interpolation, and schema validation."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import ValidationError

from private_ai_deployment_kit.errors import ConfigError
from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.validation import ValidatedDeployment, validate_deployment

INTERPOLATION_RE = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
SECRET_NAME_RE = re.compile(
    r"(?:PASSWORD|SECRET|TOKEN|API_KEY|PRIVATE_KEY|ACCESS_KEY|CREDENTIALS)$",
    re.IGNORECASE,
)


def interpolate_environment(text: str, env: Mapping[str, str] | None = None) -> str:
    """Expand ``${VAR}`` and ``${VAR:-default}`` in configuration text.

    Missing variables without defaults are configuration errors. Secret-like
    variables may not have defaults, which prevents accidental committed
    credentials.
    """

    environment = os.environ if env is None else env

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        if name in environment:
            return environment[name]
        if default is None:
            raise ConfigError(
                f"environment variable {name!r} is not set and has no default",
                details=[f"define {name} or use ${{{name}:-<non-secret default>}}"],
            )
        if SECRET_NAME_RE.search(name):
            raise ConfigError(
                f"secret-like variable {name!r} must not have a configuration default",
                details=["supply secrets through the deployment env file or a secrets manager"],
            )
        return default

    return INTERPOLATION_RE.sub(replace, text)


def _format_validation_error(exc: ValidationError) -> list[str]:
    details: list[str] = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"].replace("Value error, ", "")
        details.append(f"{location}: {message}" if location else message)
    return details


def parse_deployment(
    data: object,
    *,
    profile_override: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ValidatedDeployment:
    if not isinstance(data, dict):
        raise ConfigError("configuration root must be a YAML mapping")
    try:
        config = DeploymentConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(
            "configuration does not match the DeploymentConfig schema",
            details=_format_validation_error(exc),
        ) from exc

    environment = os.environ if env is None else env
    effective_profile = (
        profile_override or environment.get("DEPLOY_KIT_PROFILE") or config.spec.profile
    )
    return validate_deployment(config, effective_profile)


def load_deployment(
    path: Path | str,
    *,
    profile_override: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ValidatedDeployment:
    config_path = Path(path).expanduser()
    if not config_path.exists():
        raise ConfigError(f"configuration file not found: {config_path}")
    if not config_path.is_file():
        raise ConfigError(f"configuration path is not a regular file: {config_path}")
    try:
        raw = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read configuration file {config_path}: {exc}") from exc

    interpolated = interpolate_environment(raw, env)
    try:
        data = yaml.safe_load(interpolated)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    return parse_deployment(data, profile_override=profile_override, env=env)


def resolve_config_path(explicit: Path | None, env: Mapping[str, str] | None = None) -> Path:
    environment = os.environ if env is None else env
    if explicit is not None:
        return Path(explicit).expanduser()
    value = environment.get("PAI_CONFIG_FILE")
    if not value:
        raise ConfigError(
            "no configuration supplied",
            details=["pass --config PATH or set PAI_CONFIG_FILE"],
        )
    return Path(value).expanduser()