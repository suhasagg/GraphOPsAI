import os
from dataclasses import dataclass, field


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    mode: str = field(default_factory=lambda: env("GRAPHOPS_MODE", "demo"))
    operator_key: str = field(default_factory=lambda: env("GRAPHOPS_OPERATOR_KEY"))
    viewer_key: str = field(default_factory=lambda: env("GRAPHOPS_VIEWER_KEY"))
    state_path: str = field(default_factory=lambda: env("GRAPHOPS_STATE_PATH", "./data/checkpoints.sqlite"))
    postgres_url: str = field(default_factory=lambda: env("GRAPHOPS_POSTGRES_URL"))
    neo4j_uri: str = field(default_factory=lambda: env("NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: env("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: env("NEO4J_PASSWORD"))
    neo4j_database: str = field(default_factory=lambda: env("NEO4J_DATABASE", "neo4j"))
    prometheus_url: str = field(default_factory=lambda: env("PROMETHEUS_URL", "http://localhost:9090"))
    prometheus_token: str = field(default_factory=lambda: env("PROMETHEUS_TOKEN"))
    elasticsearch_url: str = field(default_factory=lambda: env("ELASTICSEARCH_URL", "http://localhost:9200"))
    elasticsearch_token: str = field(default_factory=lambda: env("ELASTICSEARCH_TOKEN"))
    elasticsearch_index: str = field(default_factory=lambda: env("ELASTICSEARCH_INDEX", "graphops-logs-*"))
    openai_key: str = field(default_factory=lambda: env("OPENAI_API_KEY"))
    model: str = field(default_factory=lambda: env("OPENAI_MODEL", "gpt-4.1-mini"))
    embedding_model: str = field(default_factory=lambda: env("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"))
    vector_search: bool = field(default_factory=lambda: env("GRAPHOPS_VECTOR_SEARCH", "false").lower() == "true")
    max_rounds: int = 3
    timeout: float = 8.0

    def validate(self):
        if self.mode not in {"demo", "live"}:
            raise ValueError("GRAPHOPS_MODE must be demo or live")
        if min(len(self.operator_key), len(self.viewer_key)) < 24 or self.operator_key == self.viewer_key:
            raise ValueError("Set distinct viewer/operator keys, each at least 24 characters")
        if self.mode == "live" and not all([self.postgres_url, self.neo4j_password,
                self.prometheus_token, self.elasticsearch_token]):
            raise ValueError("Live mode requires PostgreSQL, Neo4j credentials and telemetry tokens")
        if self.vector_search and not self.openai_key:
            raise ValueError("Vector search requires OPENAI_API_KEY")
