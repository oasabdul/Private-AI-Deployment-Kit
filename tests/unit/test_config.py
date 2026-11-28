"""Configuration schema, interpolation, and profile compatibility tests."""

from __future__ import annotations

import copy

import pytest

from private_ai_deployment_kit.config import (
    interpolate_environment,
    load_deployment,
    parse_deployment,
    resolve_config_path,
)
from private_ai_deployment_kit.errors import ConfigError, UnsupportedError
from tests.conftest import EXAMPLE_FILES, example_data, write_config


def test_all_examples_validate() -> None:
    for profile, filename in EXAMPLE_FILES.items():
        deployment = load_deployment(f"examples/{filename}", env={})
        assert deployment.profile.name == profile
        assert deployment.config.spec.profile == profile
        assert deployment.plan.service_names()


def test_unknown_top_level_key_rejected(minimal_data: dict) -> None:
    minimal_data["unexpected"] = True
    with pytest.raises(ConfigError, match="schema"):
        parse_deployment(minimal_data, env={})


def test_unknown_nested_key_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["runtime"]["mystery"] = 1
    with pytest.raises(ConfigError, match="schema") as exc:
        parse_deployment(minimal_data, env={})
    assert any("runtime.mystery" in detail for detail in exc.value.details)


def test_missing_required_field_rejected(minimal_data: dict) -> None:
    del minimal_data["spec"]["data_dir"]
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


@pytest.mark.parametrize("field", ["apiVersion", "kind"])
def test_invalid_api_kind_rejected(minimal_data: dict, field: str) -> None:
    minimal_data[field] = "wrong/v1"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_invalid_metadata_name_rejected(minimal_data: dict) -> None:
    minimal_data["metadata"]["name"] = "Bad_Name"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


@pytest.mark.parametrize("port", [0, 70000, -1])
def test_invalid_gateway_port_rejected(minimal_data: dict, port: int) -> None:
    minimal_data["spec"]["gateway"]["port"] = port
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_duplicate_host_port_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["gateway"]["port"] = 8000
    with pytest.raises(ConfigError, match="invalid") as exc:
        parse_deployment(minimal_data, env={})
    assert any("host port 8000" in detail for detail in exc.value.details)


def test_image_requires_tag(minimal_data: dict) -> None:
    minimal_data["spec"]["runtime"]["image"] = "vllm/vllm-openai"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_image_digest_accepted(minimal_data: dict) -> None:
    minimal_data["spec"]["runtime"]["image"] = (
        "vllm/vllm-openai@sha256:" + "a" * 64
    )
    deployment = parse_deployment(minimal_data, env={})
    assert deployment.plan.models[0].image.endswith("a" * 64)


def test_relative_model_path_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["model"]["path"] = "models/relative"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_local_model_path_required(minimal_data: dict) -> None:
    del minimal_data["spec"]["model"]["path"]
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_huggingface_model_path_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["model"]["source"] = "huggingface"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_model_path_parent_segments_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["model"]["path"] = "/var/lib/pai/../secrets"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_gpu_required_for_included_runtime(minimal_data: dict) -> None:
    minimal_data["spec"]["gpu"]["count"] = 0
    with pytest.raises(ConfigError, match="invalid"):
        parse_deployment(minimal_data, env={})


def test_tensor_parallel_size_exceeds_gpu_count(minimal_data: dict) -> None:
    minimal_data["spec"]["runtime"]["tensor_parallel_size"] = 2
    with pytest.raises(ConfigError, match="invalid") as exc:
        parse_deployment(minimal_data, env={})
    assert any("total tensor-parallel" in detail for detail in exc.value.details)


def test_gpu_count_bound_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["gpu"]["count"] = 17
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_multi_model_requires_at_least_two_models(multi_model_data: dict) -> None:
    multi_model_data["spec"]["models"] = multi_model_data["spec"]["models"][:1]
    with pytest.raises(UnsupportedError, match="between 2"):
        parse_deployment(multi_model_data, env={})


def test_duplicate_model_aliases_rejected(multi_model_data: dict) -> None:
    multi_model_data["spec"]["models"][1]["alias"] = multi_model_data["spec"]["models"][0]["alias"]
    with pytest.raises(ConfigError, match="invalid") as exc:
        parse_deployment(multi_model_data, env={})
    assert any("aliases must be unique" in detail for detail in exc.value.details)


def test_derived_alias_collision_rejected(multi_model_data: dict) -> None:
    for model in multi_model_data["spec"]["models"]:
        model.pop("alias", None)
        model["id"] = "Qwen/Qwen2.5-7B-Instruct"
    with pytest.raises(ConfigError, match="aliases"):
        parse_deployment(multi_model_data, env={})


def test_duplicate_runtime_ports_rejected(multi_model_data: dict) -> None:
    multi_model_data["spec"]["models"][1]["port"] = multi_model_data["spec"]["models"][0]["port"]
    with pytest.raises(ConfigError, match="distinct host port"):
        parse_deployment(multi_model_data, env={})


def test_unimplemented_multi_node_profile_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["profile"] = "multi-node"
    with pytest.raises(UnsupportedError, match="roadmap") as exc:
        parse_deployment(minimal_data, env={})
    assert exc.value.exit_code == 4


def test_unknown_profile_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["profile"] = "imaginary"
    with pytest.raises(UnsupportedError, match="supported profiles"):
        parse_deployment(minimal_data, env={})


def test_minimal_forbids_observability(minimal_data: dict) -> None:
    minimal_data["spec"]["observability"]["enabled"] = True
    with pytest.raises(UnsupportedError, match="does not include observability"):
        parse_deployment(minimal_data, env={})


def test_production_requires_observability(production_data: dict) -> None:
    production_data["spec"]["observability"]["enabled"] = False
    with pytest.raises(UnsupportedError, match="requires observability"):
        parse_deployment(production_data, env={})


def test_external_runtime_not_supported_by_minimal(minimal_data: dict) -> None:
    minimal_data["spec"]["runtime"]["mode"] = "external"
    minimal_data["spec"]["runtime"]["upstream_url"] = "http://10.0.0.30:8000"
    minimal_data["spec"]["runtime"]["image"] = None
    with pytest.raises(UnsupportedError, match="external"):
        parse_deployment(minimal_data, env={})


def test_private_api_external_runtime_valid(private_api_data: dict, tmp_path) -> None:
    private_api_data["spec"]["secrets"]["env_file"] = str(tmp_path / "pai.env")
    deployment = parse_deployment(private_api_data, env={})
    assert deployment.plan.models == ()
    assert "runtime" not in deployment.plan.service_names()
    assert any("external runtime" in warning for warning in deployment.warnings)


def test_private_api_external_gpu_settings_warn(private_api_data: dict) -> None:
    private_api_data["spec"]["gpu"]["count"] = 1
    deployment = parse_deployment(private_api_data, env={})
    assert any("gpu settings are ignored" in warning for warning in deployment.warnings)


def test_caddy_requires_email(production_data: dict) -> None:
    production_data["spec"]["tls"]["email"] = None
    with pytest.raises(ConfigError):
        parse_deployment(production_data, env={})


def test_caddy_requires_enabled(production_data: dict) -> None:
    production_data["spec"]["tls"]["enabled"] = False
    with pytest.raises(ConfigError):
        parse_deployment(production_data, env={})


def test_tls_requires_https_public_url(production_data: dict) -> None:
    production_data["spec"]["tls"]["mode"] = "external"
    production_data["spec"]["gateway"]["public_url"] = "http://inference.example.com"
    with pytest.raises(ConfigError, match="invalid"):
        parse_deployment(production_data, env={})


def test_caddy_port_conflict_rejected(production_data: dict) -> None:
    production_data["spec"]["gateway"]["port"] = 80
    with pytest.raises(ConfigError, match="invalid") as exc:
        parse_deployment(production_data, env={})
    assert any("80" in detail for detail in exc.value.details)


def test_alertmanager_port_conflict_rejected(monitored_data: dict) -> None:
    monitored_data["spec"]["gateway"]["port"] = 9093
    with pytest.raises(ConfigError, match="invalid") as exc:
        parse_deployment(monitored_data, env={})
    assert any("9093" in detail for detail in exc.value.details)


def test_secret_names_must_be_uppercase(minimal_data: dict) -> None:
    minimal_data["spec"]["secrets"]["required"] = ["postgres_password"]
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_duplicate_secret_names_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["secrets"]["required"] = ["EXTRA_TOKEN", "EXTRA_TOKEN"]
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_secret_defaults_rejected() -> None:
    with pytest.raises(ConfigError, match="secret-like"):
        interpolate_environment("${POSTGRES_PASSWORD:-fallback-value}", {})


def test_environment_interpolation_with_default() -> None:
    text = "host: ${PAI_TEST_HOST:-10.0.0.11}\nother: ${PAI_TEST_VALUE:-plain}"
    output = interpolate_environment(text, {})
    assert "10.0.0.11" in output
    assert "plain" in output


def test_environment_interpolation_prefers_environment() -> None:
    output = interpolate_environment("host: ${PAI_TEST_HOST:-10.0.0.11}", {"PAI_TEST_HOST": "host.example"})
    assert output == "host: host.example"


def test_missing_interpolation_variable_rejected() -> None:
    with pytest.raises(ConfigError, match="PAI_MISSING"):
        interpolate_environment("host: ${PAI_MISSING}", {})


def test_file_loading_interpolates(tmp_path) -> None:
    minimal = minimal_data_text()
    trimmed = minimal.replace("host: 10.0.0.11", "host: ${PAI_TEST_TARGET_HOST:-10.0.0.11}")
    path = tmp_path / "config.yaml"
    path.write_text(trimmed, encoding="utf-8")
    deployment = load_deployment(path, env={})
    assert deployment.config.spec.target.host == "10.0.0.11"


def test_profile_override_is_applied(minimal_data: dict) -> None:
    with pytest.raises(UnsupportedError, match="requires observability"):
        parse_deployment(minimal_data, profile_override="single-server-production", env={})


def test_environment_profile_override(minimal_data: dict) -> None:
    with pytest.raises(UnsupportedError, match="requires observability"):
        parse_deployment(
            minimal_data,
            env={"DEPLOY_KIT_PROFILE": "single-server-production"},
        )


def test_public_url_credentials_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["gateway"]["public_url"] = "https://user:pass@example.com"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_invalid_ssh_user_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["target"]["ssh_user"] = "Bad User"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_invalid_retention_rejected(production_data: dict) -> None:
    production_data["spec"]["observability"]["retention"] = "15 days"
    with pytest.raises(ConfigError):
        parse_deployment(production_data, env={})


def test_relative_env_file_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["secrets"]["env_file"] = "pai.env"
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_both_model_forms_rejected(minimal_data: dict) -> None:
    minimal_data["spec"]["models"] = [copy.deepcopy(minimal_data["spec"]["model"])]
    with pytest.raises(ConfigError):
        parse_deployment(minimal_data, env={})


def test_resolve_config_path_uses_environment(tmp_path) -> None:
    expected = tmp_path / "config.yaml"
    assert resolve_config_path(None, {"PAI_CONFIG_FILE": str(expected)}) == expected


def test_resolve_config_path_requires_value() -> None:
    with pytest.raises(ConfigError, match="no configuration"):
        resolve_config_path(None, {})


def test_write_config_helper_round_trip(tmp_path) -> None:
    data = example_data("minimal")
    path = write_config(tmp_path, data)
    deployment = load_deployment(path, env={})
    assert deployment.config.metadata.name == "local-gpu"


def minimal_data_text() -> str:
    import yaml

    return yaml.safe_dump(example_data("minimal"), sort_keys=False)