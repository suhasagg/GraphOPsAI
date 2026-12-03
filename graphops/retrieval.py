"""Live adapters. Read-only, bounded, parameterized queries; no arbitrary agent SQL/Cypher."""
import logging
import math
import re
import httpx
from neo4j import GraphDatabase, Query
from .domain import evidence, SERVICE_RE

log = logging.getLogger(__name__)
PATHS = """
MATCH (s:Service {id:$service})
MATCH p=(s)-[:DEPENDS_ON*1..3]->(d:Service)
WITH p ORDER BY length(p) LIMIT 40
RETURN [n IN nodes(p) | n.id] AS nodes, [r IN relationships(p) | type(r)] AS relationships
"""
CONTEXT = """
MATCH (s:Service) WHERE s.id IN $services
CALL (s) {
  OPTIONAL MATCH (d:Deployment)-[:MODIFIES]->(s)
  WHERE d.timestamp >= datetime($start) AND d.timestamp <= datetime($end)
  RETURN collect(d{.id,.version, timestamp:toString(d.timestamp)})[0..5] AS deployments
}
CALL (s) {
  OPTIONAL MATCH (i:Incident)-[:AFFECTS]->(s)
  WHERE i.timestamp < datetime($start)
  RETURN collect(i{.id,.summary, timestamp:toString(i.timestamp)})[0..5] AS incidents
}
OPTIONAL MATCH (t:Team)-[:OWNS]->(s)
RETURN s.id AS service, deployments, incidents, collect(t.name)[0..5] AS owners
"""
RUNBOOKS = """
MATCH (r:Runbook)-[:DOCUMENTS]->(s:Service)
WHERE s.id IN $services
WITH r,s, size([term IN $terms WHERE toLower(r.text) CONTAINS term]) AS lexical
RETURN r.id AS id, r.text AS text, s.id AS service, lexical
ORDER BY lexical DESC, id LIMIT 20
"""
VECTOR = """
CALL db.index.vector.queryNodes('runbook_embedding', 30, $embedding) YIELD node, score
MATCH (node)-[:DOCUMENTS]->(s:Service) WHERE s.id IN $services
RETURN node.id AS id, node.text AS text, s.id AS service, score
ORDER BY score DESC LIMIT 20
"""

def redact(text):
    text = re.sub(r"(?i)(bearer\s+)[\w.\-+/=]+", r"\1[REDACTED]", str(text))
    text = re.sub(r"(?i)((?:password|api[_-]?key|token|secret)\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]", text)
    return text[:800]


def finite(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError):
        return None


class LiveSources:
    def __init__(self, settings, openai=None):
        self.cfg = settings
        self.ai = openai
        self.driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password),
                                           connection_timeout=settings.timeout, max_transaction_retry_time=2)
        self.http = httpx.Client(timeout=httpx.Timeout(settings.timeout), follow_redirects=False)

    def close(self):
        self.driver.close()
        self.http.close()

    def _read(self, query, **params):
        with self.driver.session(database=self.cfg.neo4j_database, default_access_mode="READ") as session:
            return [dict(r) for r in session.run(Query(query, timeout=self.cfg.timeout), params)]

    def graph(self, state):
        rows, errors = [], []
        try:
            p = self._read(PATHS, service=state['service'])
            services = list(dict.fromkeys([state['service']] + [n for r in p for n in r['nodes'] if isinstance(n, str) and SERVICE_RE.fullmatch(n)]))[:12]
            for r in p:
                rows.append(evidence("dependency", state['service'], " → ".join(r['nodes']), r, "neo4j:service-path"))
            context = self._read(CONTEXT, services=services, start=state['start'], end=state['end'])
            if not context:
                errors.append("Service not found in topology")
            for r in context:
                s = r['service']
                for d in r['deployments']:
                    if d and d.get('id'):
                        rows.append(evidence("deployment", s, f"Deployment {d.get('version')} at {d.get('timestamp')}", d, "neo4j:deployment"))
                for i in r['incidents']:
                    if i and i.get('id'):
                        rows.append(evidence("history", s, redact(i.get('summary', '')), {"id": i['id'], "timestamp": i.get('timestamp')}, "neo4j:incident"))
                for t in r['owners']:
                    rows.append(evidence("owner", s, redact(t), {}, "neo4j:team"))
            terms = list(dict.fromkeys(re.findall(r"[a-z0-9]{3,}", state['question'].lower())))[:15]
            lexical = self._read(RUNBOOKS, services=services, terms=terms)
            semantic = []
            if self.cfg.vector_search:
                try:
                    emb = self.ai.embeddings.create(model=self.cfg.embedding_model, input=state['question'], dimensions=1536).data[0].embedding
                    semantic = self._read(VECTOR, embedding=emb, services=services)
                except Exception:
                    log.warning("Vector retrieval failed")
                    errors.append("Vector retrieval unavailable")
            # Reciprocal rank fusion: combine lexical and vector result ranks.
            scores, docs = {}, {}
            for result in (lexical, semantic):
                for rank, r in enumerate(result, 1):
                    key = (r['id'], r['service'])
                    docs[key] = r
                    scores[key] = scores.get(key, 0) + 1/(60+rank)
            for key in sorted(scores, key=scores.get, reverse=True)[:8]:
                r = docs[key]
                rows.append(evidence("runbook", r['service'], redact(r['text']), {"id": r['id'], "rrf": scores[key]}, "neo4j:runbook"))
        except Exception:
            log.warning("Graph retrieval failed")
            errors.append("Graph retrieval unavailable")
        return rows, errors

    @staticmethod
    def _headers(token):
        return {"Authorization": f"Bearer {token}"} if token else {}

    def metrics(self, state):
        rows, errors = [], []
        # Query contract: http_requests_total{service,status}. Values at incident end.
        for svc in state['targets']:
            if not SERVICE_RE.fullmatch(svc):
                errors.append("Invalid service ID")
                continue
            # SERVICE_RE excludes quotes, braces and whitespace; no raw user PromQL.
            exprs = {"error_ratio": f'sum(rate(http_requests_total{{service="{svc}",status=~"5.."}}[5m])) / sum(rate(http_requests_total{{service="{svc}"}}[5m]))',
                     "p95_latency_seconds": f'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{service="{svc}"}}[5m])))'}
            for name, expr in exprs.items():
                try:
                    response = self.http.get(self.cfg.prometheus_url.rstrip('/')+'/api/v1/query', params={"query": expr, "time": state['end']}, headers=self._headers(self.cfg.prometheus_token))
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get('status') != 'success' or payload.get('warnings'):
                        raise ValueError("Incomplete metrics")
                    result = payload['data']['result']
                    if not result or (v := finite(result[0]['value'][1])) is None:
                        errors.append(f"Missing {name} for {svc}")
                        continue
                    threshold = .05 if name == 'error_ratio' else 1.0
                    rows.append(evidence("metric", svc, f"{name}={v:.4g}", {"metric": name, "value": v, "threshold": threshold, "anomaly": v >= threshold, "timestamp": result[0]['value'][0]}, "prometheus:instant-query"))
                except Exception:
                    errors.append(f"Metrics unavailable: {svc}/{name}")
        return rows, errors

    def logs(self, state):
        rows, errors = [], []
        for svc in state['targets']:
            try:
                body = {"size": 5, "track_total_hits": False, "sort": [{"@timestamp": "desc"}],
                        "_source": ["@timestamp", "service.name", "log.level", "message"],
                        "query": {"bool": {"filter": [{"term": {"service.name": svc}}, {"terms": {"log.level": ["error", "fatal", "ERROR", "FATAL"]}}, {"range": {"@timestamp": {"gte": state['start'], "lte": state['end']}}}]}}}
                r = self.http.post(self.cfg.elasticsearch_url.rstrip('/')+'/'+self.cfg.elasticsearch_index+'/_search', json=body, headers=self._headers(self.cfg.elasticsearch_token))
                r.raise_for_status()
                p = r.json()
                if p.get('timed_out') or p.get('_shards', {}).get('failed', 0):
                    errors.append(f"Incomplete log retrieval: {svc}")
                for hit in p['hits']['hits']:
                    src = hit['_source']
                    msg = redact(src.get('message',''))
                    rows.append(evidence("log", svc, msg, {"document_id": hit['_id'], "timestamp": src.get('@timestamp'), "local_failure": bool(re.search(r"pool exhausted|out of memory|rejected connection|disk full", msg, re.I))}, "elasticsearch:error-log"))
            except Exception:
                errors.append(f"Logs unavailable: {svc}")
        return rows, errors
