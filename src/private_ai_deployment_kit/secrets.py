"""Secret-name handling for rendered env examples.

Only names are ever rendered. Values are supplied at deploy time.
"""

from __future__ import annotations

from private_ai_deployment_kit.validation import ValidatedDeployment

_SECRET_COMMENTS = {
    "HF_TOKEN": "Hugging Face token for gated/private model downloads.",
    "POSTGRES_PASSWORD": "Password for the PostgreSQL 'pai' application user.",
    "REDIS_PASSWORD": "Password for Redis.",
    "METERING_API_KEY": "Ingest API key the gateway uses to authenticate to the usage-metering service.",
    "GRAFANA_ADMIN_PASSWORD": "Grafana administrator password.",
}


def env_example_entries(deployment: ValidatedDeployment) -> list[dict[str, str]]:
    entries = [
        {
            "name": "PAI_LOG_LEVEL",
            "value": "info",
            "comment": "debug, info, warning, or error.",
            "secret": "false",
        },
        {
            "name": "PAI_LOG_FORMAT",
            "value": "json",
            "comment": "json or text.",
            "secret": "false",
        },
        {
            "name": "DEPLOY_KIT_SECRETS_DIR",
            "value": deployment.config.spec.secrets.secrets_dir,
            "comment": "Read-only host directory mounted at /etc/pai/secrets.",
            "secret": "false",
        },
    ]
    for name in deployment.secret_names:
        entries.append(
            {
                "name": name,
                "value": "",
                "comment": _SECRET_COMMENTS.get(
                    name, "Required by this deployment; value is never rendered."
                ),
                "secret": "true",
            }
        )
    return entries