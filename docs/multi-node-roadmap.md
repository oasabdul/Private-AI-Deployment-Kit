# Multi-node roadmap

Multi-node deployment is **not implemented in 0.1.0**. The `multi-node` profile is
listed for visibility, but `validate`, `render`, and `deploy` reject it with exit
code 4. The kit targets one Docker host. Kubernetes, Helm, and cluster schedulers
are explicitly out of scope for this release.

## Why it is not implemented

The current design assumes:

- one Docker daemon and one Compose project;
- local bind mounts for models;
- local named volumes for PostgreSQL/Redis/Prometheus/Grafana;
- a single gateway attached to one host's networks;
- host-local health checks and `docker compose exec` for datastores.

Distributing these safely requires scheduling, shared storage, service discovery,
cross-node networking, distributed health, and a different backup model. Claiming
multi-node with this code would be dishonest.

## Candidate architecture (future)

A future version could add:

- a per-node agent or Ansible inventory with node roles (GPU, control plane,
  observability);
- an external PostgreSQL/Redis (managed or highly available) instead of local
  containers;
- object storage or a distributed filesystem for models (repository 08);
- a load balancer/gateway tier with multiple gateway replicas;
- Prometheus federation or remote write, plus centralized alerting;
- node identity in metrics (`node_id`) and per-node GPU accounting;
- rolling upgrade orchestration with drain/cordon semantics.

Kubernetes/Helm may be evaluated later, but 0.1.0 must not smuggle in partial
cluster manifests.

## What you can do today

- Deploy one independent stack per host with distinct `metadata.name` values.
- Put an external load balancer in front of the gateways.
- Scrape each host's Prometheus with a central Prometheus (or remote write).
- Keep separate databases per host, or integrate external services only after
  extending the schema (not supported in 0.1.0).
- Use repository 01 for node bootstrap, 08 for model distribution, 03 for
  gateway routing, and 11 for centralized security once its service contract is
  implemented.

## Status reporting

Do not describe a multi-node deployment as supported by this repository until:

- the schema and profiles include node roles and placement;
- tests cover multi-host rendering and failure modes;
- backup/upgrade semantics are defined for distributed state;
- documentation and verification commands exist for real multi-node runs.

Until then, use single-host profiles. The roadmap entry is a design marker, not a
feature.