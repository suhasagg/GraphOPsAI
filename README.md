# ◈ GraphOps AI

**Evidence-grounded agentic GraphRAG for distributed-system incident investigation.**

GraphOps AI combines a service dependency knowledge graph with operational telemetry, historical incidents, deployment events and runbooks to generate cited root-cause hypotheses. A bounded evaluator loop requests additional evidence and a persistent human-in-the-loop workflow records a manual remediation-review decision. It never executes a rollback or makes infrastructure changes.

This is a production-oriented reference implementation, not a certified production deployment. The demo is explicitly synthetic; live adapters are supplied but were not exercised against real external services in the authoring environment. See [verification](docs/VERIFICATION.md) and [operating boundaries](docs/OPERATIONS.md).

## Quick start — reproducible demo

Requirements: Docker with Compose, or Python 3.11–3.13 (3.12 recommended). The demo uses native LangGraph and persistent SQLite checkpointing; no Neo4j server, telemetry services or LLM API key is needed.

```bash
python scripts/setup_env.py
docker compose up --build
```

Open **http://localhost:8000**. Copy the operator key from your local `.env` into the dashboard. Investigate `payment-service` or `api-gateway`. The synthetic example should identify `redis-cache` as a plausible failure source after two investigation rounds, and pause for a manual rollback-review approval. Use a rationale and approve or reject. The UI displays evidence, service dependencies, uncertainty, decision and handoff record.

The demo intentionally ignores LLM synthesis even if a key is set. For an unknown service, it returns an inconclusive investigation after the retry budget.

### Run without Docker

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
python scripts/setup_env.py  # only if .env does not exist
set -a; source .env; set +a
uvicorn graphops.api:app --host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 32
```

Run tests with `pytest -q`. API schema: `/docs` (the interactive Swagger UI uses CDN assets by default and the strict CSP blocks those assets; use `/openapi.json` or the bundled dashboard instead).

## Example investigation

![Synthetic payment incident investigation](docs/graphics/incident-investigation.svg)

This is an illustrative graphic recreated from the deterministic demo data, not a screenshot of a running deployment. The error ratios, deployment and evidence labels match `graphops/demo.py`.

## Architecture

![Agentic investigation architecture](docs/graphics/agent-workflow.svg)


```mermaid
flowchart TD
  A[Investigation API] --> S[Supervisor]
  S --> G[GraphRAG specialist subgraph]
  S --> M[Metrics specialist subgraph]
  S --> L[Logs specialist subgraph]
  G --> J[Fan-in: all specialists finished]
  M --> J
  L --> J
  J --> H[Root-cause synthesis]
  H --> E[Evidence evaluator]
  E -->|Missing evidence; budget remains| S
  E -->|Budget exhausted| I[Inconclusive]
  E -->|Evidence checks passed; investigate| C[Completed]
  E -->|Rollback review proposed| P[Persistent human approval interrupt]
  P -->|Rejected| R[Rejected]
  P -->|Approved| O[Manual review handoff record]
  G --- N[(Neo4j)]
  M --- Q[(Prometheus)]
  L --- X[(Elasticsearch)]
  P --- D[(SQLite / PostgreSQL checkpoints)]
```

| Module | Implementation |
|---|---|
| `graphops/workflow.py` | Native LangGraph StateGraph, three specialist subgraphs, explicit fan-in barrier, bounded evaluator loop, `interrupt()` approval |
| `graphops/retrieval.py` | Parameterized Neo4j/Cypher, up to 3-hop service dependencies, deployment/incident/runbook enrichment, optional embedding search and rank fusion, Prometheus and Elasticsearch |
| `graphops/domain.py` | Typed state, stable evidence IDs, deterministic root-cause ranking, structural evidence validator and manual handoff policy |
| `graphops/demo.py` | Deterministic synthetic telemetry and topology |
| `graphops/api.py` | FastAPI, UUID-based retry/idempotency, viewer/operator roles, bounded concurrency, persistent checkpoints, health and metrics endpoints |
| `graphops/static/` | Responsive incident dashboard, graph visualization, evidence explorer, human approval |
| `scripts/ingest.py` | Reviewed JSON snapshot ingestion, constraints, optional runbook embedding index |
| `deploy/kubernetes.yaml` | Single-replica deployment template for externally managed live data sources |
| `tests/` | Domain, LangGraph workflow and API authorization/idempotency tests |

### Why GraphRAG instead of ordinary RAG?

![Service dependency knowledge graph](docs/graphics/service-knowledge-graph.svg)


A vector-only search can find similar incident reports, but cannot reliably reconstruct the live dependency path. GraphOps first retrieves service relationships using Neo4j, expands the telemetry target set, and then gathers operational evidence for the discovered services. It also retrieves deployment history and linked runbooks. Optional embedding similarity is fused with lexical ranking for runbooks; graph paths are retained as independent evidence.

```cypher
MATCH (s:Service {id:$service})
MATCH p=(s)-[:DEPENDS_ON*1..3]->(d:Service)
WITH p ORDER BY length(p) LIMIT 40
RETURN [n IN nodes(p) | n.id] AS nodes,
       [r IN relationships(p) | type(r)] AS relationships
```

```python
# Actual orchestration pattern from workflow.py (excerpt)
graph.add_edge('supervisor', 'graph')
graph.add_edge('supervisor', 'metrics')
graph.add_edge('supervisor', 'logs')
graph.add_edge(['graph', 'metrics', 'logs'], 'synthesize')
```

The list of start nodes is a join barrier: synthesis waits for every specialist. Each subgraph returns only its own evidence and error fields, so concurrent updates do not collide. On a subsequent round the supervisor expands its targets using retrieved paths. A round limit prevents infinite cycles. See [architecture walkthrough](docs/ARCHITECTURE.md).

## Live mode

1. Provision Neo4j 5.26+ (or compatible newer server), PostgreSQL, Prometheus and Elasticsearch. Deploy the API on a private network behind TLS; keep the instance single-worker/single-replica. Use distinct least-privilege credentials for query and ingestion roles.
2. Generate `.env` with `python scripts/setup_env.py`, set `GRAPHOPS_MODE=live`, PostgreSQL DSN, Neo4j credentials, telemetry URLs and bearer tokens. When running inside Docker, use externally reachable DNS names, not `localhost` for external services.
3. Ingest a reviewed topology snapshot using the separate ingestion role. Update the sample deployment timestamp if testing a particular window. The snapshot alone does not create real telemetry.

```bash
export NEO4J_URI='neo4j+s://YOUR-HOST'
export NEO4J_INGEST_USER='YOUR-INGEST-USER'
# Inject NEO4J_INGEST_PASSWORD securely via your secret manager.
python scripts/ingest.py examples/topology.json
```

4. Configure the Prometheus and Elasticsearch schema described in [data contracts](docs/ARCHITECTURE.md). Start the API. `/readyz` verifies checkpoint access only, not every telemetry backend. Retrieval failures fail closed rather than silently substituting demo data.
5. Optionally enable LLM-assisted synthesis with `OPENAI_API_KEY` and `OPENAI_MODEL`; enable vector runbook retrieval with `GRAPHOPS_VECTOR_SEARCH=true` after ingestion with `--embed` and waiting for `runbook_embedding` to become ONLINE. Use the same embedding model and dimension (1536) for ingestion and retrieval.

LLM input contains question and selected telemetry/runbook summaries. Obtain data-governance approval before enabling external model calls. The redaction routine is only a limited best-effort filter, not a full DLP system. With no key, live mode uses deterministic hypothesis generation.

## API

All incident requests require `Authorization: Bearer <key>`. Viewer can read; operator can investigate and decide. Use the same UUID and exact original request to safely retry.

| Method | Endpoint | Role |
|---|---|---|
| POST | `/api/v1/investigations` | Operator |
| GET | `/api/v1/investigations/{uuid}` | Viewer/operator |
| POST | `/api/v1/investigations/{uuid}/approval` | Operator |
| GET | `/healthz`, `/readyz` | Unauthenticated |
| GET | `/metrics` | Viewer/operator |

Use `scripts/smoke.py` for a local demo API walkthrough. It generates a fresh UUID, investigates, verifies the expected candidate and records an approval. The `executed` flag remains false.

## Production boundary

![Authoring-time verification summary](docs/graphics/verification-summary.svg)


This repository includes application source, not managed infrastructure or a claim of production certification. Live backend connectivity, dependency compatibility, load tests, penetration testing, disaster recovery and integration CI must be validated before production. The service is deliberately single-process; shared role tokens are not per-user identity. There is no automatic infrastructure rollback, distributed task queue, Kafka streaming ingestion, MCP endpoint or production OIDC provider. A manual approval handoff lives in persistent workflow state rather than a separate immutable audit service. See [operating boundaries](docs/OPERATIONS.md).

## References

- [LangGraph StateGraph and fan-in semantics](https://reference.langchain.com/python/langgraph/graph/state/StateGraph/add_edge)
- [LangGraph interrupt](https://reference.langchain.com/python/langgraph/types/interrupt)
- [Neo4j Python driver documentation](https://neo4j.com/docs/python-manual/current/)
- [Neo4j query API](https://neo4j.com/docs/python-manual/current/query-simple/)

GraphOps AI is an independent reference project; not affiliated with or endorsed by Netflix, Amazon, Google, Microsoft or any other company.

## Google Ads engineering — repository-specific visual design gallery

Ads incident investigation. Existing service-dependency GraphRAG and bounded evaluator loop adapted conceptually to advertising measurement reliability. The ten diagrams below are independent conceptual proposals; they do not claim Google integration, deployment, measured results or affiliation.

### 01. Conversion outage dependency graph

![GraphOPsAI: Conversion outage dependency graph](docs/graphics/google-ads/01-system-architecture.svg)

**Concept and architecture.** Trace measurement dependencies; a conversion drop is not automatically a demand decline.

**How to read it.** Nodes represent domain entities; links are proposed dependencies or associations. Components: Conversion drop; Conversion action; Tag deployment; Event collector; Ingestion queue; Reporting store.

### 02. Incident evidence timeline

![GraphOPsAI: Incident evidence timeline](docs/graphics/google-ads/02-knowledge-graph.svg)

**Concept and architecture.** Correlate time-aligned signals without treating sequence alone as proof.

**How to read it.** Read the sequence from left to right; each stage preserves the relevant evidence or state. Components: Healthy baseline; Tag deployment; Collector errors; Conversion anomaly; Recovery observation.

### 03. Investigation loop

![GraphOPsAI: Investigation loop](docs/graphics/google-ads/03-agent-workflow.svg)

**Concept and architecture.** Bounded retry requests additional evidence; abstain if unresolved.

**How to read it.** Branches represent separate inputs or analyses that must be reconciled at the downstream stage. Components: Incident request; Dependency traversal; Telemetry retrieval; Rank hypotheses; Evidence evaluator.

### 04. Hypothesis discrimination

![GraphOPsAI: Hypothesis discrimination](docs/graphics/google-ads/04-data-pipeline.svg)

**Concept and architecture.** Test each hypothesis against positive and contradictory evidence.

**How to read it.** Compare the distinct criteria or scenarios; cells are not numerical measurements. Components: Tracking defect; Reporting delay; Budget change; Demand shift; Landing page failure; Auction change.

### 05. Google incident source mapping

![GraphOPsAI: Google incident source mapping](docs/graphics/google-ads/05-governance.svg)

**Concept and architecture.** Use account-level reports plus separately authorized service telemetry; no internal Google telemetry assumed.

**How to read it.** The rows separate source inputs from proposed normalization and analysis outputs. Components: Ads change events; GA4 aggregate diagnostics; Cloud Monitoring; Scoped normalization; Temporal evidence graph; Incident report.

### 06. Blast radius

![GraphOPsAI: Blast radius](docs/graphics/google-ads/06-evaluation.svg)

**Concept and architecture.** Dependency reachability estimates affected components, not proven lost revenue.

**How to read it.** Nodes represent domain entities; links are proposed dependencies or associations. Components: Shared event collector; Search conversion; Shopping conversion; PMax reporting; GA4 events; Dashboard.

### 07. Remediation review

![GraphOPsAI: Remediation review](docs/graphics/google-ads/07-use-case.svg)

**Concept and architecture.** Existing workflow records review only; never rolls back or modifies Google Ads.

**How to read it.** Read the sequence from left to right; each stage preserves the relevant evidence or state. Components: Cited hypothesis; Proposed mitigation; Risk check; Independent approval; Manual handoff.

### 08. Observability dimensions

![GraphOPsAI: Observability dimensions](docs/graphics/google-ads/08-cloud-deployment.svg)

**Concept and architecture.** Proposed metrics align timestamps and account scope; thresholds must be calibrated.

**How to read it.** Compare the distinct criteria or scenarios; cells are not numerical measurements. Components: Error rate; Queue age; Event freshness; Conversion lag; Change timestamps; Evidence confidence.

### 09. Evidence confidence

![GraphOPsAI: Evidence confidence](docs/graphics/google-ads/09-domain-controls.svg)

**Concept and architecture.** Record both supporting and contradictory facts; do not claim causal certainty.

**How to read it.** Branches represent separate inputs or analyses that must be reconciled at the downstream stage. Components: Root-cause candidate; Supporting evidence; Contradictory evidence; Uncertainty assessment.

### 10. Incident validation cases

![GraphOPsAI: Incident validation cases](docs/graphics/google-ads/10-domain-validation.svg)

**Concept and architecture.** Evaluate root-cause recall, evidence citation and failure behavior.

**How to read it.** Read the sequence from left to right; each stage preserves the relevant evidence or state. Components: Known synthetic fault; Missing telemetry; Multiple faults; Unauthorized tenant; Bounded abstention.
