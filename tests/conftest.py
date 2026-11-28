"""Pytest fixtures and configuration builders."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from private_ai_deployment_kit.config import load_deployment, parse_deployment
from private_ai_deployment_kit.validation import ValidatedDeployment

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"

EXAMPLE_FILES = {
    "minimal": "minimal.yaml",
    "single-server-production": "single-server-production.yaml",
    "multi-model": "multi-model.yaml",
    "private-api": "private-api.yaml",
    "monitored": "monitored.yaml",
}


def example_data(profile: str) -> dict[str, Any]:
    path = EXAMPLES / EXAMPLE_FILES[profile]
    return copy.deepcopy(yaml.safe_load(path.read_text(encoding="utf-8")))


def write_config(tmp_path: Path, data: dict[str, Any], name: str = "deployment.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def deployment_from_data(
    data: dict[str, Any],
    *,
    profile: str | None = None,
) -> ValidatedDeployment:
    return parse_deployment(data, profile_override=profile, env={})


def deployment_for(profile: str, tmp_path: Path) -> ValidatedDeployment:
    data = example_data(profile)
    data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    return deployment_from_data(data)


@pytest.fixture
def minimal_data() -> dict[str, Any]:
    return example_data("minimal")


@pytest.fixture
def production_data() -> dict[str, Any]:
    return example_data("single-server-production")


@pytest.fixture
def monitored_data() -> dict[str, Any]:
    return example_data("monitored")


@pytest.fixture
def private_api_data() -> dict[str, Any]:
    return example_data("private-api")


@pytest.fixture
def multi_model_data() -> dict[str, Any]:
    return example_data("multi-model")


@pytest.fixture
def valid_deployment(minimal_data: dict[str, Any], tmp_path: Path) -> ValidatedDeployment:
    minimal_data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    return deployment_from_data(minimal_data)


@pytest.fixture
def config_file(tmp_path: Path, minimal_data: dict[str, Any]) -> Path:
    return write_config(tmp_path, minimal_data)


@pytest.fixture
def example_config_paths() -> list[Path]:
    return sorted(EXAMPLES.glob("*.yaml"))


@pytest.fixture
def load_example_deployment() -> Any:
    def load(path: Path) -> ValidatedDeployment:
        return load_deployment(path, env={})

    return load