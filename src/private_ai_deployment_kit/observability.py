"""Prometheus, Alertmanager, and gateway configuration builders."""

from __future__ import annotations

from typing import Any

from private_ai_deployment_kit.schemas import DeploymentConfig
from private_ai_deployment_kit.stack import (
    GATEWAY_CONTAINER_PORT,
    METERING_PORT,
    RUNTIME_CONTAINER_PORT,
    SECURITY_PORT,
    StackPlan,
    model_alias,
)


def build_prometheus_config(config: DeploymentConfig, plan: StackPlan) -> dict[str, Any]:
    scrape_configs: list[dict[str, Any]] = [
        {
            "job_name": "prometheus",
            "static_configs": [{"targets": ["127.0.0.1:9090"]}],
        },
        {
            "job_name": "gateway",
            "metrics_path": "/metrics",
            "static_configs": [
                {"targets": [f"gateway:{GATEWAY_CONTAINER_PORT}"], "labels": {"service": "gateway"}}
            ],
        },
    ]
    for model in plan.models:
        scrape_configs.append(
            {
                "job_name": f"runtime-{model.alias}",
                "metrics_path": "/metrics",
                "static_configs": [
                    {
                        "targets": [f"{model.service_name}:{RUNTIME_CONTAINER_PORT}"],
                        "labels": {"service": "runtime", "model": model.alias},
                    }
                ],
            }
        )
    if plan.include_metering:
        scrape_configs.append(
            {
                "job_name": "metering",
                "metrics_path": "/metrics",
                "static_configs": [
                    {"targets": [f"metering:{METERING_PORT}"], "labels": {"service": "metering"}}
                ],
            }
        )
    if plan.include_security:
        scrape_configs.append(
            {
                "job_name": "security",
                "metrics_path": "/metrics",
                "static_configs": [
                    {"targets": [f"security:{SECURITY_PORT}"], "labels": {"service": "security"}}
                ],
            }
        )
    if plan.include_node_exporter:
        scrape_configs.append(
            {
                "job_name": "node-exporter",
                "static_configs": [{"targets": ["node-exporter:9100"]}],
            }
        )
    if plan.include_dcgm_exporter:
        scrape_configs.append(
            {
                "job_name": "dcgm-exporter",
                "static_configs": [{"targets": ["dcgm-exporter:9400"]}],
            }
        )

    document: dict[str, Any] = {
        "global": {
            "scrape_interval": "15s",
            "evaluation_interval": "30s",
            "scrape_timeout": "10s",
        },
        "rule_files": ["/etc/prometheus/alerts.yml"],
        "scrape_configs": scrape_configs,
    }
    if plan.include_alertmanager:
        document["alerting"] = {
            "alertmanagers": [
                {
                    "static_configs": [
                        {"targets": ["alertmanager:9093"]},
                    ]
                }
            ]
        }
    return document


def build_alert_rules(plan: StackPlan) -> dict[str, Any]:
    groups: list[dict[str, Any]] = [
        {
            "name": "pai-availability",
            "rules": [
                {
                    "alert": "PaiGatewayDown",
                    "expr": 'up{job="gateway"} == 0',
                    "for": "2m",
                    "labels": {"severity": "critical"},
                    "annotations": {
                        "summary": "Private inference gateway is down",
                        "description": "Prometheus cannot scrape the gateway for two minutes.",
                    },
                }
            ],
        }
    ]
    if plan.models:
        groups[0]["rules"].append(
            {
                "alert": "PaiRuntimeDown",
                "expr": 'up{job=~"runtime-.*"} == 0',
                "for": "2m",
                "labels": {"severity": "critical"},
                "annotations": {
                    "summary": "Inference runtime is down",
                    "description": "A model runtime has been unscrapeable for two minutes.",
                },
            }
        )
    if plan.include_dcgm_exporter:
        groups.append(
            {
                "name": "pai-gpu",
                "rules": [
                    {
                        "alert": "PaiGpuSaturated",
                        "expr": "avg by (gpu, UUID) (DCGM_FI_DEV_GPU_UTIL) > 95",
                        "for": "15m",
                        "labels": {"severity": "warning"},
                        "annotations": {
                            "summary": "GPU utilization sustained above 95%",
                            "description": "Sustained saturation can increase queue latency.",
                        },
                    },
                    {
                        "alert": "PaiGpuMemoryHigh",
                        "expr": (
                            "avg by (gpu, UUID) (DCGM_FI_DEV_FB_USED) "
                            "/ (avg by (gpu, UUID) (DCGM_FI_DEV_FB_USED) "
                            "+ avg by (gpu, UUID) (DCGM_FI_DEV_FB_FREE)) > 0.95"
                        ),
                        "for": "10m",
                        "labels": {"severity": "warning"},
                        "annotations": {
                            "summary": "GPU memory above 95%",
                            "description": "Headroom is low; new requests may fail.",
                        },
                    },
                ],
            }
        )
    return {"groups": groups}


def build_alertmanager_config() -> dict[str, Any]:
    return {
        "route": {
            "receiver": "default",
            "group_by": ["alertname", "severity"],
            "group_wait": "30s",
            "group_interval": "5m",
            "repeat_interval": "4h",
        },
        "receivers": [{"name": "default"}],
        "inhibit_rules": [
            {
                "source_matchers": ["severity = critical"],
                "target_matchers": ["severity = warning"],
                "equal": ["alertname"],
            }
        ],
    }


def build_gateway_config(config: DeploymentConfig, plan: StackPlan) -> dict[str, Any]:
    models = []
    if plan.models:
        for model in plan.models:
            models.append(
                {
                    "alias": model.alias,
                    "upstream": model.upstream_url,
                    "backend": "openai",
                    "health_path": model.health_path,
                    "timeout_seconds": 120,
                }
            )
    else:
        assert config.spec.runtime.upstream_url is not None
        models.append(
            {
                "alias": plan_models_alias(config),
                "upstream": config.spec.runtime.upstream_url,
                "backend": "openai",
                "health_path": "/health",
                "timeout_seconds": 120,
            }
        )

    auth: dict[str, Any] = {
        "enabled": True,
        "mode": "local",
        "keys_file": f"/etc/pai/secrets/{config.spec.secrets.keys_file}",
    }
    if plan.include_security:
        auth = {
            "enabled": True,
            "mode": "security-service",
            "security_service_url": f"http://security:{SECURITY_PORT}",
        }
    spec: dict[str, Any] = {
        "server": {"host": "0.0.0.0", "port": GATEWAY_CONTAINER_PORT},
        "models": models,
        "auth": auth,
    }
    if plan.include_metering:
        spec["metering"] = {
            "enabled": True,
            "url": f"http://metering:{METERING_PORT}",
            "api_key": "${METERING_API_KEY}",
        }
    return {
        "apiVersion": "pai/v1",
        "kind": "GatewayConfig",
        "metadata": {"name": config.metadata.name},
        "spec": spec,
    }


def plan_models_alias(config: DeploymentConfig) -> str:
    return model_alias(config.spec.model_list()[0])