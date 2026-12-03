"""Pure domain types and policy logic; no external dependencies."""
from __future__ import annotations
from hashlib import sha256
import json
import re
from typing import TypedDict, NotRequired

SERVICE_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z")


class Evidence(TypedDict):
    id: str
    kind: str
    service: str
    summary: str
    data: dict
    source: str


def evidence(kind: str, service: str, summary: str, data: dict, source: str) -> Evidence:
    raw = json.dumps([kind, service, summary, data, source], sort_keys=True, default=str)
    return {"id": sha256(raw.encode()).hexdigest()[:24], "kind": kind, "service": service,
            "summary": summary[:1200], "data": data, "source": source}


class State(TypedDict):
    incident_id: str
    service: str
    question: str
    start: str
    end: str
    mode: str
    round: NotRequired[int]
    targets: NotRequired[list[str]]
    graph_evidence: NotRequired[list[Evidence]]
    metric_evidence: NotRequired[list[Evidence]]
    log_evidence: NotRequired[list[Evidence]]
    graph_errors: NotRequired[list[str]]
    metric_errors: NotRequired[list[str]]
    log_errors: NotRequired[list[str]]
    hypothesis: NotRequired[dict]
    evaluation: NotRequired[dict]
    decision: NotRequired[dict]
    handoff: NotRequired[dict]
    status: NotRequired[str]


def all_evidence(state: State) -> list[Evidence]:
    return [e for k in ("graph_evidence", "metric_evidence", "log_evidence") for e in state.get(k, [])]


def candidates(state: State) -> list[str]:
    names = [state["service"]]
    for e in state.get("graph_evidence", []):
        if e["kind"] == "dependency":
            names.extend(e["data"].get("nodes", []))
    return list(dict.fromkeys(n for n in names if isinstance(n, str) and SERVICE_RE.fullmatch(n)))[:12]


def rule_hypothesis(state: State) -> dict:
    """Rank only observed signals. Correlation is not proof of causation."""
    ev = all_evidence(state)
    options = []
    for service in candidates(state):
        relevant = [e for e in ev if e["service"] == service]
        metric = [e for e in relevant if e["kind"] == "metric" and e["data"].get("anomaly") is True]
        logs = [e for e in relevant if e["kind"] == "log"]
        deploy = [e for e in relevant if e["kind"] == "deployment"]
        if not metric or not logs:
            continue
        # Prefer evidence of a direct local failure over upstream propagated errors.
        local = any(e["data"].get("local_failure") is True for e in logs)
        score = 2 + int(local) * 3 + int(bool(deploy))
        topology = [e for e in ev if e["kind"] == "dependency" and service in e["data"].get("nodes", [])]
        refs = [e["id"] for e in metric + logs + deploy + topology[:3]]
        options.append((score, service, refs, bool(deploy)))
    if not options:
        return {"candidate": None, "summary": "Insufficient correlated telemetry for a root-cause hypothesis.",
                "evidence_ids": [], "action": "investigate", "uncertainties": ["Collect additional metrics and logs."]}
    _, svc, refs, deployed = max(options, key=lambda x: x[0])
    return {"candidate": svc, "summary": f"{svc} is a plausible failure source based on anomalous metrics and error logs.",
            "evidence_ids": refs, "action": "review_rollback" if deployed else "investigate",
            "uncertainties": ["Temporal correlation does not establish causation; verify with traces or a controlled experiment."]}


def evaluate(state: State, hypothesis: dict) -> dict:
    ev = {e["id"]: e for e in all_evidence(state)}
    refs = hypothesis.get("evidence_ids", [])
    svc = hypothesis.get("candidate")
    reasons = []
    if not isinstance(refs, list) or not all(isinstance(x, str) and x in ev for x in refs):
        return {"passed": False, "reasons": ["Unknown or invalid evidence references."]}
    cited = [ev[x] for x in refs]
    if not isinstance(svc, str) or svc not in candidates(state):
        reasons.append("Candidate not within observed service topology.")
    if svc != state["service"] and not any(e["kind"] == "dependency" and svc in e["data"].get("nodes", []) for e in cited):
        reasons.append("Missing cited graph path to candidate.")
    if not any(e["service"] == svc and e["kind"] == "metric" and e["data"].get("anomaly") is True for e in cited):
        reasons.append("Missing cited anomalous metric for candidate.")
    if not any(e["service"] == svc and e["kind"] == "log" for e in cited):
        reasons.append("Missing cited error log for candidate.")
    if hypothesis.get("action") not in {"review_rollback", "investigate"}:
        reasons.append("Action is not allowlisted.")
    if hypothesis.get("action") == "review_rollback" and not any(e["kind"] == "deployment" and e["service"] == svc for e in cited):
        reasons.append("Rollback review requires a cited recent deployment.")
    for field in ("graph_errors", "metric_errors", "log_errors"):
        if state.get(field):
            reasons.append(f"Incomplete retrieval: {field}")
    return {"passed": not reasons, "reasons": reasons,
            "scope": "Structural evidence consistency; not proof of causation or semantic verification."}


def handoff_record(state: State, approved: bool, actor: str, reason: str) -> dict:
    if not approved or not state.get("evaluation", {}).get("passed"):
        raise ValueError("Approved, evaluated hypothesis required")
    h = state["hypothesis"]
    if h["action"] != "review_rollback":
        raise ValueError("Action not eligible for handoff")
    return {"id": sha256((state["incident_id"] + ":rollback-review").encode()).hexdigest(),
            "service": h["candidate"], "action": h["action"], "actor": actor,
            "reason": reason, "evidence_ids": h["evidence_ids"],
            "status": "approved_for_manual_review", "executed": False}
