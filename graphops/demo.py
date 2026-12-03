"""Explicit synthetic data. Never used as a fallback for live mode."""
from .domain import evidence

class DemoSources:
    def graph(self, state):
        service = state['service']
        paths = {"api-gateway": [["api-gateway", "payment-service"], ["api-gateway", "payment-service", "redis-cache"], ["api-gateway", "payment-service", "fraud-service"]],
                 "payment-service": [["payment-service", "redis-cache"], ["payment-service", "fraud-service"]],
                 "redis-cache": [["payment-service", "redis-cache"]]}
        rows = [evidence("dependency", service, " → ".join(p), {"nodes": p, "relationships": ["DEPENDS_ON"]*(len(p)-1)}, "demo:topology") for p in paths.get(service, [])]
        if service in paths:
            rows.extend([evidence("deployment", "redis-cache", "Redis configuration release v2.4 within incident window", {"version": "v2.4", "timestamp": state['start']}, "demo:deployment"),
                         evidence("history", "redis-cache", "Historical connection-pool incident; review max connections", {"incident": "DEMO-42"}, "demo:history"),
                         evidence("runbook", "redis-cache", "Inspect maxclients, rejected connections and deployment diff before rollback", {"runbook_id": "RB-REDIS"}, "demo:runbook"),
                         evidence("owner", "redis-cache", "Platform Cache Team", {"team": "Platform Cache Team"}, "demo:ownership")])
        return rows, []

    def metrics(self, state):
        results = []
        for service in state['targets']:
            value = {"payment-service": .12, "redis-cache": .24, "api-gateway": .08, "fraud-service": .001}.get(service, .001)
            results.append(evidence("metric", service, f"5xx ratio {value:.1%}", {"value": value, "metric": "error_ratio", "anomaly": value >= .05, "timestamp": state['end']}, "demo:metrics"))
        return results, []

    def logs(self, state):
        messages = {"payment-service": "Upstream Redis request timed out", "api-gateway": "Payment upstream returned 503", "redis-cache": "Local connection pool exhausted; rejected connection"}
        return [evidence("log", service, messages[service], {"timestamp": state['end'], "local_failure": service == "redis-cache"}, "demo:logs") for service in state['targets'] if service in messages], []

    def close(self):
        pass
