# Architecture walkthrough

## 1. State and concurrency

`State` is a TypedDict containing the immutable investigation identity, window, target service, question, mode, current round, specialist outputs, hypothesis, evaluation and decision. Graph, metrics and logs write separate keys; these fields are replaced on each round rather than appended, avoiding stale evidence in an approval. LangGraph checkpoints retain prior superstep history according to the configured saver. The supervisor is the only writer of target set/round. There is no `operator.add` reducer because branches never write the same fields.

Each specialist is a native compiled subgraph with a retrieval node; wrappers project its output to disjoint keys. The parent uses a list-valued add_edge for a synchronization barrier. This avoids invoking synthesis before the slowest specialist completes. Dependencies discovered on round one require another round even if the starting service has correlated errors. Retry is limited to three rounds and a graph recursion limit of 40. A topology retrieval is bounded to 40 paths, 3 hops and 12 service IDs for telemetry. This is not an exhaustive topology query, and cycles/branching can still be expensive; transaction timeout limits runtime.

## 2. Neo4j graph model

| Node | Properties |
|---|---|
| Service | id (unique), name |
| Deployment | id (unique), version, timestamp (zoned datetime) |
| Incident | id (unique), summary, timestamp (zoned datetime) |
| Team | name (unique) |
| Runbook | id (unique), text, optional embedding (1536 floats) |

Edges: `(:Service)-[:DEPENDS_ON]->(:Service)`, `(:Deployment)-[:MODIFIES]->(:Service)`, `(:Incident)-[:AFFECTS]->(:Service)`, `(:Team)-[:OWNS]->(:Service)`, `(:Runbook)-[:DOCUMENTS]->(:Service)`.

The graph is a directed downstream dependency graph. The API does not currently retrieve reverse/upstream blast radius. Ingestion performs upserts in bounded batches, not a single atomic replacement, and does not remove stale edges. For real environments use staged versioned snapshots with reconciliation and time-versioned topology, or an ingestion pipeline from a service catalog and deployment events. The current deployment query uses the requested incident window; historical incidents predate the window. Current topology may not match historical topology.

Lexical runbook ranking counts matching tokens within related runbooks. Optional vector similarity retrieves top candidates globally, filters to relevant services and fuses result ranks via RRF `1/(60+rank)`. Global top-k prefilter can miss related documents; evaluate retrieval recall before use. No automatic entity extraction from unstructured documents is included.

## 3. Telemetry data contracts

### Prometheus

- `http_requests_total{service="payment-service", status="503"}`: monotonic counter with HTTP status.
- `http_request_duration_seconds_bucket{service="payment-service", le="0.5"}`: classic histogram buckets.
- Adapter queries 5-minute error ratio and p95 latency at the requested end timestamp. It requires both signals for each target. Thresholds: 5% errors, 1 second p95 (illustrative; not universal SLOs).
- Non-finite or missing results and warnings mark retrieval incomplete. Redis and other non-HTTP components need instrumentation or service-specific PromQL templates; the supplied HTTP contract does not directly match native Redis exporter metrics.

### Elasticsearch

Default index pattern: `graphops-logs-*`. Expected keyword fields `service.name` and `log.level`, date field `@timestamp`, and text/string `message`. Queries retrieve up to five error/fatal logs per service during the incident window. Exact-match case variants are included for common error levels. Set mappings accordingly. No arbitrary agent-generated index or query.

### Evidence model

Each evidence item contains `id`, `kind`, `service`, `summary`, `data`, `source`. The ID is a truncated SHA-256 digest of canonical serialized evidence. These are reproducible identifiers, not cryptographic proof of provenance. Logs/runbooks are untrusted. A model has no tool access or credentials and cannot write graph or execute commands. Redaction is limited and does not sanitize all sensitive material.

## 4. Synthesis and evaluator

The deterministic baseline requires at least one anomalous metric and one error log on a candidate. It prioritizes locally observed error markers and a recent deployment over upstream propagated errors. Optional LLM synthesis produces a schema-checked JSON object and references exact evidence IDs. Invalid output or model outage falls back to deterministic ranking. Structural evaluator checks candidate membership, graph path reference, anomalous metric, log, action allowlist and deployment citation for rollback review. Retrieval errors and newly discovered but unqueried targets block approval. The evaluator does not verify whether prose is semantically entailed by the evidence; the report remains a hypothesis.

## 5. Human approval

`interrupt()` pauses the approval node and returns the proposal to the caller. The API uses the incident UUID as `thread_id`, persists state, and resumes only after authenticated operator input. The approval node is idempotent in that it only creates a deterministic handoff record in graph state. The API never runs shell, Kubernetes, deployment, or rollback commands. Repeated identical approval requests return the existing decision; conflicting requests get HTTP 409. With rejected approval no handoff is created. For actual production remediation, integrate a separate change-management system with strong identity, authorization, blast-radius review, immutable audit and idempotent execution.

## 6. Failure cases

- Unknown service: inconclusive after the retry budget.
- Missing metrics, unavailable graph, incomplete logs: evidence checks fail closed.
- Invalid citations or unsafe action: retry; inconclusive if not corrected.
- Client retry with same UUID and original inputs: returns state or resumes interrupted execution; does not restart a pending approval.
- Live mode never uses synthetic sources.
