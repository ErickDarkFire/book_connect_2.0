import argparse

from .. import connections
from ..config import get_settings
from .cassandra_schema import create_cassandra_schema
from .chroma_schema import create_chroma_schema
from .dgraph_schema import create_dgraph_schema
from .mongo_schema import create_mongo_schema


def create_all(reset=False):
    settings = get_settings()
    create_mongo_schema(connections.mongo_db(), reset=reset)
    create_cassandra_schema(
        connections.cassandra_session(False),
        settings.cassandra_keyspace,
        settings.cassandra_replication,
        reset=reset,
    )
    create_chroma_schema(connections.chroma_client(), settings, reset=reset)
    if settings.dgraph_enabled:
        create_dgraph_schema(connections.dgraph_client(), reset=reset)


def main():
    parser = argparse.ArgumentParser(description="Create MongoDB, Cassandra, ChromaDB and Dgraph schemas")
    parser.add_argument("--reset", action="store_true", help="drop existing structures first")
    args = parser.parse_args()
    create_all(reset=args.reset)
    message = "Schemas ready: MongoDB collections/indexes/validators, Cassandra keyspace/tables, Chroma collections"
    if get_settings().dgraph_enabled:
        message += ", Dgraph predicates/types"
    print(message)


if __name__ == "__main__":
    main()
