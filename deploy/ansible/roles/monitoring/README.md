# monitoring

Read-only verification of the rendered Prometheus and Grafana configuration and
their local health endpoints. The inference role starts the containers; this
role fails early if the monitoring configuration is missing or unhealthy.

Alertmanager is checked only when `pai_alertmanager_enabled=true`. Dashboards
are provisioned from the bundle's read-only directory and are owned by the
`gpu-inference-observability` repository. This role does not copy dashboards or
replace Grafana state.