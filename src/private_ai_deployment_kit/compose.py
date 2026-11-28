"""Build the Docker Compose document for a resolved stack plan."""

from __future__ import annotations

from typing import Any

from private_ai_deployment_kit.schemas import DEFAULT_COMPOSE_IMAGES, DeploymentConfig
from private_ai_deployment_kit.stack import (
    GATEWAY_CONTAINER_PORT,
    METERING_PORT,
    RUNTIME_CONTAINER_PORT,
    SECURITY_PORT,
    ResolvedModel,
    StackPlan,
)


def _healthy() -> dict[str, str]:
    return {"condition": "service_healthy"}


def _logging() -> dict[str, Any]:
    return {
        "driver": "json-file",
        "options": {"max-size": "50m", "max-file": "5"},
    }


def _healthcheck(
    test: list[str],
    *,
    start_period: str = "15s",
    interval: str = "15s",
    timeout: str = "10s",
    retries: int = 12,
) -> dict[str, Any]:
    return {
        "test": test,
        "interval": interval,
        "timeout": timeout,
        "retries": retries,
        "start_period": start_period,
    }


def _python_health(url: str) -> list[str]:
    code = (
        "import urllib.request; "
        f"urllib.request.urlopen({url!r}, timeout=6).read()"
    )
    return ["CMD", "python3", "-c", code]


def _wget_health(url: str) -> list[str]:
    return ["CMD", "wget", "--spider", "-q", url]


def _limits(memory: str, cpus: str = "2.0") -> dict[str, Any]:
    return {"resources": {"limits": {"memory": memory, "cpus": cpus}}}


def _bind(source: str, target: str, *, read_only: bool = True) -> dict[str, Any]:
    volume: dict[str, Any] = {"type": "bind", "source": source, "target": target}
    if read_only:
        volume["read_only"] = True
    return volume


def _volume(source: str, target: str) -> dict[str, Any]:
    return {"type": "volume", "source": source, "target": target}


def _port(target: int, published: int, host_ip: str) -> dict[str, Any]:
    return {
        "target": target,
        "published": str(published),
        "host_ip": host_ip,
        "protocol": "tcp",
    }


def _gpu_reservation(count: int, *, all_devices: bool = False) -> dict[str, Any]:
    device: dict[str, Any] = {
        "driver": "nvidia",
        "count": "all" if all_devices else count,
        "capabilities": ["gpu"],
    }
    return {"resources": {"reservations": {"devices": [device]}}}


def _runtime_command(model: ResolvedModel) -> tuple[list[str], list[str]]:
    model_source = model.path if model.source == "local" and model.path else model.model_id
    if model.engine == "vllm":
        entrypoint = ["python3", "-m", "vllm.entrypoints.openai.api_server"]
        command = [
            "--model",
            model_source,
            "--served-model-name",
            model.served_model_name,
            "--host",
            "0.0.0.0",
            "--port",
            str(RUNTIME_CONTAINER_PORT),
            "--tensor-parallel-size",
            str(model.tensor_parallel_size),
            "--disable-log-requests",
        ]
        if model.source == "huggingface":
            command.extend(["--revision", model.revision])
    else:
        entrypoint = ["python3", "-m", "sglang.launch_server"]
        command = [
            "--model-path",
            model_source,
            "--served-model-name",
            model.served_model_name,
            "--host",
            "0.0.0.0",
            "--port",
            str(RUNTIME_CONTAINER_PORT),
            "--tp-size",
            str(model.tensor_parallel_size),
        ]
        if model.source == "huggingface":
            command.extend(["--revision", model.revision])
    return entrypoint, command


def _runtime_service(
    config: DeploymentConfig,
    plan: StackPlan,
    model: ResolvedModel,
) -> dict[str, Any]:
    entrypoint, command = _runtime_command(model)
    environment = {}
    volumes: list[dict[str, Any]] = []
    if model.source == "local" and model.path:
        volumes.append(_bind(model.path, "/models/model"))
    if model.source == "huggingface":
        environment["HF_TOKEN"] = "${HF_TOKEN}"
        environment["HF_HOME"] = "/models/hf-cache"
        volumes.append(_volume("pai-hf-cache", "/models/hf-cache"))

    service: dict[str, Any] = {
        "image": model.image,
        "entrypoint": entrypoint,
        "command": command,
        "restart": "unless-stopped",
        "ports": [_port(RUNTIME_CONTAINER_PORT, model.port, "127.0.0.1")],
        "volumes": volumes,
        "healthcheck": _healthcheck(
            _python_health(f"http://127.0.0.1:{RUNTIME_CONTAINER_PORT}/health"),
            start_period="300s",
            interval="20s",
            timeout="10s",
            retries=30,
        ),
        "deploy": _gpu_reservation(model.tensor_parallel_size),
        "shm_size": "16gb",
        "logging": _logging(),
        "networks": ["backend"],
    }
    if environment:
        service["environment"] = environment
    if model.tensor_parallel_size > 1:
        service["ipc"] = "host"
    return service


def _gateway_service(config: DeploymentConfig, plan: StackPlan) -> dict[str, Any]:
    environment = {
        "PAI_LOG_LEVEL": "${PAI_LOG_LEVEL:-info}",
        "PAI_LOG_FORMAT": "json",
        "PAI_SERVICE_NAME": "private-inference-gateway",
        "GATEWAY_CONFIG_FILE": "/etc/pai/gateway/config.yaml",
    }
    depends_on: dict[str, dict[str, str]] = {}
    for model in plan.models:
        depends_on[model.service_name] = _healthy()
    if plan.include_metering:
        environment["METERING_URL"] = f"http://metering:{METERING_PORT}"
        environment["METERING_API_KEY"] = "${METERING_API_KEY}"
        depends_on["metering"] = _healthy()
    if plan.include_security:
        environment["SECURITY_URL"] = f"http://security:{SECURITY_PORT}"
        depends_on["security"] = _healthy()

    host_ip = "127.0.0.1" if plan.include_caddy else "0.0.0.0"
    service: dict[str, Any] = {
        "image": config.spec.gateway.image or DEFAULT_COMPOSE_IMAGES["gateway"],
        "restart": "unless-stopped",
        "ports": [_port(GATEWAY_CONTAINER_PORT, config.spec.gateway.port, host_ip)],
        "environment": environment,
        "volumes": [
            _bind("./gateway/config.yaml", "/etc/pai/gateway/config.yaml"),
            _bind("${DEPLOY_KIT_SECRETS_DIR}", "/etc/pai/secrets"),
        ],
        "healthcheck": _healthcheck(
            _python_health(f"http://127.0.0.1:{GATEWAY_CONTAINER_PORT}/health"),
            start_period="30s",
        ),
        "deploy": _limits("1g", "2.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["edge", "backend"],
    }
    if depends_on:
        service["depends_on"] = depends_on
    return service


def _postgres_service(plan: StackPlan) -> dict[str, Any]:
    volumes: list[dict[str, Any]] = [
        _volume("pai-postgres-data", "/var/lib/postgresql/data")
    ]
    if plan.include_security:
        volumes.append(
            _bind(
                "./postgres/init.sql",
                "/docker-entrypoint-initdb.d/10-create-security-db.sql",
            )
        )
    return {
        "image": DEFAULT_COMPOSE_IMAGES["postgres"],
        "restart": "unless-stopped",
        "environment": {
            "POSTGRES_DB": "pai",
            "POSTGRES_USER": "pai",
            "POSTGRES_PASSWORD": "${POSTGRES_PASSWORD}",
            "PGDATA": "/var/lib/postgresql/data/pgdata",
        },
        "volumes": volumes,
        "healthcheck": _healthcheck(
            ["CMD", "pg_isready", "-U", "pai", "-d", "pai"],
            start_period="20s",
            interval="10s",
            timeout="5s",
            retries=12,
        ),
        "deploy": _limits("2g", "2.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _redis_service() -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["redis"],
        "restart": "unless-stopped",
        "command": [
            "redis-server",
            "--appendonly",
            "yes",
            "--requirepass",
            "${REDIS_PASSWORD}",
        ],
        "environment": {
            "REDIS_PASSWORD": "${REDIS_PASSWORD}",
            "REDISCLI_AUTH": "${REDIS_PASSWORD}",
        },
        "volumes": [_volume("pai-redis-data", "/data")],
        "healthcheck": _healthcheck(
            ["CMD", "redis-cli", "ping"],
            start_period="10s",
            interval="10s",
            timeout="5s",
            retries=12,
        ),
        "deploy": _limits("512m", "1.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _control_plane_dependencies(plan: StackPlan) -> dict[str, dict[str, str]]:
    return {
        service: _healthy()
        for service, included in (("postgres", plan.include_database), ("redis", plan.include_redis))
        if included
    }


def _migration_service(
    *,
    image: str,
    command: list[str],
    environment: dict[str, str],
) -> dict[str, Any]:
    return {
        "image": image,
        "restart": "no",
        "command": command,
        "environment": environment,
        "depends_on": {"postgres": _healthy()},
        "deploy": _limits("512m", "1.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _metering_migration_service() -> dict[str, Any]:
    return _migration_service(
        image=DEFAULT_COMPOSE_IMAGES["metering"],
        command=["migrate", "--config", "/app/config.yaml"],
        environment={
            "DATABASE_URL": "postgresql://pai:${POSTGRES_PASSWORD}@postgres:5432/pai",
            "PAI_LOG_LEVEL": "${PAI_LOG_LEVEL:-info}",
            "PAI_LOG_FORMAT": "json",
            "PAI_SERVICE_NAME": "inference-usage-metering-migrate",
        },
    )


def _security_migration_service() -> dict[str, Any]:
    database_url = (
        "postgresql+psycopg://pai:${POSTGRES_PASSWORD}@postgres:5432/pai_security"
    )
    return _migration_service(
        image=DEFAULT_COMPOSE_IMAGES["security"],
        command=[
            "migrate",
            "--config",
            "/etc/inference-security/config.yaml",
            "--no-bootstrap",
        ],
        environment={
            "SECURITY_DATABASE_URL": database_url,
            "DATABASE_URL": database_url,
            "PAI_LOG_LEVEL": "${PAI_LOG_LEVEL:-info}",
            "PAI_LOG_FORMAT": "json",
            "PAI_SERVICE_NAME": "inference-security-migrate",
        },
    )


def _metering_service(plan: StackPlan) -> dict[str, Any]:
    depends_on = _control_plane_dependencies(plan)
    depends_on["metering-migrate"] = {"condition": "service_completed_successfully"}
    return {
        "image": DEFAULT_COMPOSE_IMAGES["metering"],
        "restart": "unless-stopped",
        "ports": [_port(METERING_PORT, METERING_PORT, "127.0.0.1")],
        "environment": {
            "DATABASE_URL": "postgresql://pai:${POSTGRES_PASSWORD}@postgres:5432/pai",
            "REDIS_URL": "redis://:${REDIS_PASSWORD}@redis:6379/0",
            "PAI_LOG_LEVEL": "${PAI_LOG_LEVEL:-info}",
            "PAI_LOG_FORMAT": "json",
            "PAI_SERVICE_NAME": "inference-usage-metering",
        },
        "healthcheck": _healthcheck(
            _python_health(f"http://127.0.0.1:{METERING_PORT}/health"),
            start_period="30s",
        ),
        "depends_on": depends_on,
        "deploy": _limits("512m", "1.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _security_service(plan: StackPlan) -> dict[str, Any]:
    database_url = (
        "postgresql+psycopg://pai:${POSTGRES_PASSWORD}@postgres:5432/pai_security"
    )
    depends_on = _control_plane_dependencies(plan)
    depends_on["security-migrate"] = {"condition": "service_completed_successfully"}
    return {
        "image": DEFAULT_COMPOSE_IMAGES["security"],
        "restart": "unless-stopped",
        "ports": [_port(SECURITY_PORT, SECURITY_PORT, "127.0.0.1")],
        "environment": {
            "SECURITY_DATABASE_URL": database_url,
            "DATABASE_URL": database_url,
            "REDIS_URL": "redis://:${REDIS_PASSWORD}@redis:6379/0",
            "PAI_LOG_LEVEL": "${PAI_LOG_LEVEL:-info}",
            "PAI_LOG_FORMAT": "json",
            "PAI_SERVICE_NAME": "inference-security",
        },
        "volumes": [_bind("${DEPLOY_KIT_SECRETS_DIR}", "/etc/pai/secrets")],
        "healthcheck": _healthcheck(
            _python_health(f"http://127.0.0.1:{SECURITY_PORT}/health"),
            start_period="30s",
        ),
        "depends_on": depends_on,
        "deploy": _limits("512m", "1.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _prometheus_service(config: DeploymentConfig, plan: StackPlan) -> dict[str, Any]:
    command = [
        "--config.file=/etc/prometheus/prometheus.yml",
        "--storage.tsdb.path=/prometheus",
        f"--storage.tsdb.retention.time={config.spec.observability.retention}",
        "--web.listen-address=0.0.0.0:9090",
    ]
    volumes = [
        _bind("./prometheus/prometheus.yml", "/etc/prometheus/prometheus.yml"),
        _bind("./prometheus/alerts.yml", "/etc/prometheus/alerts.yml"),
        _volume("pai-prometheus-data", "/prometheus"),
    ]
    if plan.include_alertmanager:
        volumes.append(
            _bind("./prometheus/alertmanager.yml", "/etc/alertmanager/alertmanager.yml")
        )
    service: dict[str, Any] = {
        "image": DEFAULT_COMPOSE_IMAGES["prometheus"],
        "restart": "unless-stopped",
        "command": command,
        "ports": [
            _port(9090, config.spec.observability.prometheus_port, "127.0.0.1")
        ],
        "volumes": volumes,
        "healthcheck": _healthcheck(
            _wget_health("http://127.0.0.1:9090/-/healthy"),
            start_period="20s",
            interval="15s",
            retries=10,
        ),
        "deploy": _limits("1g", "2.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }
    return service


def _grafana_service(config: DeploymentConfig) -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["grafana"],
        "restart": "unless-stopped",
        "ports": [_port(3000, config.spec.observability.grafana_port, "127.0.0.1")],
        "environment": {
            "GF_SECURITY_ADMIN_USER": "admin",
            "GF_SECURITY_ADMIN_PASSWORD": "${GRAFANA_ADMIN_PASSWORD}",
            "GF_USERS_ALLOW_SIGN_UP": "false",
            "GF_AUTH_ANONYMOUS_ENABLED": "false",
            "GF_SERVER_HTTP_ADDR": "0.0.0.0",
        },
        "volumes": [
            _bind("./grafana/provisioning", "/etc/grafana/provisioning"),
            _bind("./grafana/dashboards", "/var/lib/grafana/dashboards"),
            _volume("pai-grafana-data", "/var/lib/grafana"),
        ],
        "healthcheck": _healthcheck(
            _wget_health("http://127.0.0.1:3000/api/health"),
            start_period="30s",
        ),
        "depends_on": {"prometheus": _healthy()},
        "deploy": _limits("512m", "1.0"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _alertmanager_service() -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["alertmanager"],
        "restart": "unless-stopped",
        "command": [
            "--config.file=/etc/alertmanager/alertmanager.yml",
            "--storage.path=/alertmanager",
            "--web.listen-address=0.0.0.0:9093",
        ],
        "ports": [_port(9093, 9093, "127.0.0.1")],
        "volumes": [
            _bind("./prometheus/alertmanager.yml", "/etc/alertmanager/alertmanager.yml"),
            _volume("pai-alertmanager-data", "/alertmanager"),
        ],
        "healthcheck": _healthcheck(
            _wget_health("http://127.0.0.1:9093/-/healthy"),
            start_period="20s",
        ),
        "deploy": _limits("256m", "0.5"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _node_exporter_service() -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["node_exporter"],
        "restart": "unless-stopped",
        "command": [
            "--path.procfs=/host/proc",
            "--path.sysfs=/host/sys",
            "--path.rootfs=/host/root",
        ],
        "volumes": [
            _bind("/proc", "/host/proc"),
            _bind("/sys", "/host/sys"),
            _bind("/", "/host/root"),
        ],
        "pid": "host",
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _dcgm_exporter_service(plan: StackPlan) -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["dcgm_exporter"],
        "restart": "unless-stopped",
        "environment": {
            "DCGM_EXPORTER_LISTEN": "0.0.0.0:9400",
            "DCGM_EXPORTER_KUBERNETES": "false",
        },
        "cap_add": ["SYS_ADMIN"],
        "deploy": _gpu_reservation(config_gpu_count(plan), all_devices=True),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["backend"],
    }


def _caddy_service() -> dict[str, Any]:
    return {
        "image": DEFAULT_COMPOSE_IMAGES["caddy"],
        "restart": "unless-stopped",
        "ports": [_port(80, 80, "0.0.0.0"), _port(443, 443, "0.0.0.0")],
        "volumes": [
            _bind("./caddy/Caddyfile", "/etc/caddy/Caddyfile"),
            _volume("pai-caddy-data", "/data"),
            _volume("pai-caddy-config", "/config"),
        ],
        "depends_on": {"gateway": _healthy()},
        "deploy": _limits("256m", "0.5"),
        "security_opt": ["no-new-privileges:true"],
        "logging": _logging(),
        "networks": ["edge"],
    }


def config_gpu_count(plan: StackPlan) -> int:
    # The validation layer guarantees a GPU is present when a runtime is deployed.
    return max((model.tensor_parallel_size for model in plan.models), default=1)


def build_compose(config: DeploymentConfig, plan: StackPlan) -> dict[str, Any]:
    services: dict[str, Any] = {}
    for model in plan.models:
        services[model.service_name] = _runtime_service(config, plan, model)
    services["gateway"] = _gateway_service(config, plan)
    if plan.include_caddy:
        services["caddy"] = _caddy_service()
    if plan.include_database:
        services["postgres"] = _postgres_service(plan)
    if plan.include_redis:
        services["redis"] = _redis_service()
    if plan.include_metering:
        services["metering-migrate"] = _metering_migration_service()
        services["metering"] = _metering_service(plan)
    if plan.include_security:
        services["security-migrate"] = _security_migration_service()
        services["security"] = _security_service(plan)
    if plan.include_prometheus:
        services["prometheus"] = _prometheus_service(config, plan)
    if plan.include_grafana:
        services["grafana"] = _grafana_service(config)
    if plan.include_alertmanager:
        services["alertmanager"] = _alertmanager_service()
    if plan.include_node_exporter:
        services["node-exporter"] = _node_exporter_service()
    if plan.include_dcgm_exporter:
        services["dcgm-exporter"] = _dcgm_exporter_service(plan)

    volumes: dict[str, dict[str, Any]] = {}
    if any(model.source == "huggingface" for model in plan.models):
        volumes["pai-hf-cache"] = {}
    if plan.include_database:
        volumes["pai-postgres-data"] = {}
    if plan.include_redis:
        volumes["pai-redis-data"] = {}
    if plan.include_prometheus:
        volumes["pai-prometheus-data"] = {}
    if plan.include_grafana:
        volumes["pai-grafana-data"] = {}
    if plan.include_alertmanager:
        volumes["pai-alertmanager-data"] = {}
    if plan.include_caddy:
        volumes["pai-caddy-data"] = {}
        volumes["pai-caddy-config"] = {}

    return {
        "name": plan.project_name,
        "services": services,
        "networks": {"edge": {"driver": "bridge"}, "backend": {"driver": "bridge"}},
        "volumes": volumes,
    }