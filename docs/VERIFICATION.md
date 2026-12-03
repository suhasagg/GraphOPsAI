# Verification report

Executed in the authoring environment:

- `python -m compileall -q graphops scripts tests` — passed.
- `node --check graphops/static/app.js` — passed.
- `pytest -q` — 12 passed, 2 test modules skipped because LangGraph and other runtime dependencies could not be installed.

The 12 executed tests cover deterministic multi-hop candidate discovery, local vs propagated failure ranking, missing evidence, invalid references, invalid candidate, unsafe action, missing deployment, approval policy, idempotent manual handoff, unknown service, stable evidence IDs and malformed citation input.

The skipped modules contain three workflow tests and one end-to-end API test. These have not been executed. The Docker build, browser UI, live service adapters, Neo4j ingestion and PostgreSQL checkpointing have not been runtime verified. Dependency installation failed because the package source exposed no compatible LangGraph distributions. No Docker daemon was available. The CI workflow is provided for execution in an environment with package access.

Do not infer a passing live integration test from the included demo fixture or from static syntax checks.
