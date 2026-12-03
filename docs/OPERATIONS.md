# Operating boundaries and production checklist

## Deployment assumptions

The API uses a single Uvicorn worker and single replica. Lock stripes serialize mutating requests by incident ID inside the process; a semaphore limits concurrent investigations to four. These controls are not distributed locks. Do not run multiple instances or allow overlapping rollouts. The Kubernetes example uses Recreate and one replica. For HA, design distributed fencing, a durable job queue, retries and per-incident transactional ownership before scaling horizontally.

API operations are synchronous and live calls can exceed typical reverse-proxy deadlines, especially when sources are down. Set controlled gateway timeouts, rate limits and request body limits; move long-running investigations to background workers before large-scale use. Configure upstream quotas and timeouts. Each external request has a timeout, not an end-to-end deadline. The application does not perform automated health monitoring or scheduled investigations.

## Security and access

Use private network and TLS at the edge and for live services. Keep `.env` out of Git; production secrets should be supplied via secret management. Shared viewer/operator bearer tokens are appropriate only for a trusted single-team pilot. Replace with OIDC, per-user role authorization, incident/tenant isolation, session protection and immutable audit before exposing to a broader user population. The recorded actor is a role, not an attributable user identity. Protect `/metrics` and restrict health endpoints to probes. The bundled CSP intentionally does not allow external Swagger UI assets; `/openapi.json` is available.

The runtime graph credentials should be read-only; ingestion uses separate write privileges. Do not permit model-generated Cypher, PromQL, URLs, shell commands or deployment commands. The backend uses parameterized templates and constrained service IDs. Log/runbook redaction is best effort. Before enabling OpenAI, review data classification, model provider terms, DLP and regional requirements. Apply egress restrictions. Prompt injection defenses are partial; the model cannot execute actions, but can still produce misleading text. Manual review must independently verify actual infrastructure state.

## Observability and data retention

`/metrics` exposes counters and duration histograms for API operations. Logs use Python logging; no tracing exporter or dashboards are configured. Integrate OpenTelemetry and configure log collection/redaction in your platform. Checkpoint data includes investigation evidence and approval decisions. Establish retention, backups, encryption, deletion and restoration procedures for SQLite/PostgreSQL. Approval decisions are persisted but not tamper-evident. `/readyz` checks checkpoint access only; monitor upstream Neo4j/Prometheus/Elasticsearch separately.

## Before go-live

- Build a reproducible lockfile after resolving dependencies, scan image and dependency vulnerabilities, pin image digest and validate all CI tests.
- Provision real Neo4j, PostgreSQL, Prometheus and Elasticsearch; test the adapter queries and field mappings against actual deployment versions and network policy.
- Evaluate topology coverage, query performance, retrieval recall, evidence correctness, false positives, model grounding and prompt injection behavior on representative incidents.
- Establish SLO-specific anomaly detection, time-series correlation, trace support and service-specific metrics. Current logic uses illustrative thresholds and latest-point signals, not causal inference.
- Add identity attribution, immutable audit, per-incident authorization, retention, monitoring, load and chaos tests, incident recovery and migration procedures.
- Keep actual remediation out of this service unless a separately governed change execution system is implemented.

Not implemented: automatic rollback, streaming Kafka ingestion, MCP server, distributed workers, OIDC, full OpenTelemetry tracing, multitenancy, production HA or formal security certification. Kubernetes manifest is a template and requires externally provisioned dependencies and secret configuration. Demo mode is the only self-contained scenario.
