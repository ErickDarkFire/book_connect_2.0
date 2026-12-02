import time
from functools import lru_cache

from pymongo import MongoClient

from .config import get_settings


@lru_cache(maxsize=1)
def mongo_client():
    settings = get_settings()
    return MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=5000, tz_aware=True)


def mongo_db():
    return mongo_client()[get_settings().mongo_db]


def _build_cluster():
    from cassandra.auth import PlainTextAuthProvider
    from cassandra.cluster import Cluster

    settings = get_settings()
    auth = None
    if settings.cassandra_user:
        auth = PlainTextAuthProvider(settings.cassandra_user, settings.cassandra_password)
    return Cluster(list(settings.cassandra_hosts), port=settings.cassandra_port, auth_provider=auth)


@lru_cache(maxsize=2)
def cassandra_session(with_keyspace=True, attempts=15, delay=4):
    from cassandra.query import dict_factory

    settings = get_settings()
    last_error = None
    for attempt in range(attempts):
        cluster = _build_cluster()
        try:
            if with_keyspace:
                session = cluster.connect(settings.cassandra_keyspace)
            else:
                session = cluster.connect()
            session.row_factory = dict_factory
            return session
        except Exception as exc:
            last_error = exc
            cluster.shutdown()
            if attempt < attempts - 1:
                time.sleep(delay)
    raise last_error


@lru_cache(maxsize=1)
def chroma_client():
    import chromadb

    settings = get_settings()
    if settings.chroma_mode == "persistent":
        return chromadb.PersistentClient(path=settings.chroma_path)
    return chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port)


@lru_cache(maxsize=1)
def dgraph_client():
    import pydgraph

    settings = get_settings()
    stub = pydgraph.DgraphClientStub(f"{settings.dgraph_host}:{settings.dgraph_grpc_port}")
    return pydgraph.DgraphClient(stub)


def health_check():
    status = {}
    try:
        mongo_client().admin.command("ping")
        status["mongodb"] = "ok"
    except Exception as exc:
        status["mongodb"] = f"error: {exc.__class__.__name__}"
    try:
        cassandra_session(False, 1, 0).execute("SELECT release_version FROM system.local")
        status["cassandra"] = "ok"
    except Exception as exc:
        status["cassandra"] = f"error: {exc.__class__.__name__}"
    try:
        chroma_client().heartbeat()
        status["chromadb"] = "ok"
    except Exception as exc:
        status["chromadb"] = f"error: {exc.__class__.__name__}"
    settings = get_settings()
    if not settings.dgraph_enabled:
        status["dgraph"] = "disabled"
    else:
        try:
            dgraph_client().check_version()
            status["dgraph"] = "ok"
        except Exception as exc:
            status["dgraph"] = f"error: {exc.__class__.__name__}"
    return status
