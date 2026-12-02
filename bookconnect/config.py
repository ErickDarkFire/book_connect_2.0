import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _get(name, default=None):
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _flag(name, default=False):
    value = _get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    mongo_uri: str
    mongo_db: str
    cassandra_hosts: tuple
    cassandra_port: int
    cassandra_keyspace: str
    cassandra_user: str
    cassandra_password: str
    cassandra_replication: int
    activity_max_buckets: int
    chroma_mode: str
    chroma_host: str
    chroma_port: int
    chroma_path: str
    chroma_books_collection: str
    chroma_passages_collection: str
    embedding_model: str
    rag_top_k: int
    semantic_max_distance: float
    anthropic_api_key: str
    llm_model: str
    dgraph_enabled: bool
    dgraph_host: str
    dgraph_grpc_port: int


def get_settings():
    hosts = tuple(h.strip() for h in _get("CASSANDRA_HOSTS", "127.0.0.1").split(",") if h.strip())
    return Settings(
        mongo_uri=_get("MONGO_URI", "mongodb://localhost:27017"),
        mongo_db=_get("MONGO_DB", "bookconnect"),
        cassandra_hosts=hosts,
        cassandra_port=int(_get("CASSANDRA_PORT", "9042")),
        cassandra_keyspace=_get("CASSANDRA_KEYSPACE", "bookconnect"),
        cassandra_user=_get("CASSANDRA_USER", ""),
        cassandra_password=_get("CASSANDRA_PASSWORD", ""),
        cassandra_replication=int(_get("CASSANDRA_REPLICATION", "1")),
        activity_max_buckets=int(_get("ACTIVITY_MAX_BUCKETS", "12")),
        chroma_mode=_get("CHROMA_MODE", "http").lower(),
        chroma_host=_get("CHROMA_HOST", "localhost"),
        chroma_port=int(_get("CHROMA_PORT", "8000")),
        chroma_path=_get("CHROMA_PATH", "./chroma_data"),
        chroma_books_collection=_get("CHROMA_BOOKS_COLLECTION", "books"),
        chroma_passages_collection=_get("CHROMA_PASSAGES_COLLECTION", "passages"),
        embedding_model=_get("EMBEDDING_MODEL", "all-MiniLM-L6-v2"),
        rag_top_k=int(_get("RAG_TOP_K", "4")),
        semantic_max_distance=float(_get("SEMANTIC_MAX_DISTANCE", "0.75")),
        anthropic_api_key=_get("ANTHROPIC_API_KEY", ""),
        llm_model=_get("LLM_MODEL", "claude-sonnet-5-5"),
        dgraph_enabled=_flag("DGRAPH_ENABLED", False),
        dgraph_host=_get("DGRAPH_HOST", "localhost"),
        dgraph_grpc_port=int(_get("DGRAPH_GRPC_PORT", "9080")),
    )
