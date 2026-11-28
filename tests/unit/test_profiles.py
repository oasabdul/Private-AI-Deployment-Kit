"""Profile metadata and CLI listing tests."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from private_ai_deployment_kit.cli import app
from private_ai_deployment_kit.profiles import (
    PROFILES,
    SUPPORTED_PROFILE_NAMES,
    all_profiles,
    get_profile,
    supported_profiles,
)


def test_exactly_five_supported_profiles() -> None:
    assert SUPPORTED_PROFILE_NAMES == (
        "minimal",
        "single-server-production",
        "multi-model",
        "private-api",
        "monitored",
    )
    assert [profile.name for profile in supported_profiles()] == list(SUPPORTED_PROFILE_NAMES)


def test_six_profiles_including_roadmap() -> None:
    assert len(all_profiles()) == 6
    assert get_profile("multi-node") is not None
    assert get_profile("multi-node").roadmap is True  # type: ignore[union-attr]
    assert get_profile("unknown") is None


def test_profile_metadata_complete() -> None:
    for profile in PROFILES.values():
        assert profile.summary
        assert profile.gpu_requirement
        assert profile.system_ram
        assert profile.disk
        assert profile.supported_gpus
        assert profile.prerequisites
        assert {"minimal", "single-server-production"} <= set(SUPPORTED_PROFILE_NAMES)


def test_profile_service_expectations() -> None:
    assert PROFILES["minimal"].database is False
    assert PROFILES["minimal"].metering is False
    assert PROFILES["single-server-production"].database is True
    assert PROFILES["single-server-production"].metering is True
    assert PROFILES["multi-model"].models_min == 2
    assert PROFILES["private-api"].security is True
    assert PROFILES["monitored"].full_observability is True


def test_profiles_json_cli() -> None:
    result = CliRunner().invoke(app, ["profiles", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["supported"] == list(SUPPORTED_PROFILE_NAMES)
    names = [profile["name"] for profile in payload["profiles"]]
    assert names[-1] == "multi-node"
    assert payload["profiles"][-1]["supported"] is False


def test_profiles_human_cli() -> None:
    result = CliRunner().invoke(app, ["profiles"])
    assert result.exit_code == 0
    assert "minimal" in result.output
    assert "roadmap" in result.output