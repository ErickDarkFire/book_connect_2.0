TABLES = {
    "activity_by_user": """
        CREATE TABLE IF NOT EXISTS activity_by_user (
            user_id text,
            bucket text,
            event_id timeuuid,
            event_type text,
            book_id text,
            book_title text,
            details map<text, text>,
            PRIMARY KEY ((user_id, bucket), event_id)
        ) WITH CLUSTERING ORDER BY (event_id DESC)
    """,
    "activity_by_user_and_type": """
        CREATE TABLE IF NOT EXISTS activity_by_user_and_type (
            user_id text,
            event_type text,
            bucket text,
            event_id timeuuid,
            book_id text,
            book_title text,
            details map<text, text>,
            PRIMARY KEY ((user_id, event_type, bucket), event_id)
        ) WITH CLUSTERING ORDER BY (event_id DESC)
    """,
    "activity_by_book": """
        CREATE TABLE IF NOT EXISTS activity_by_book (
            book_id text,
            bucket text,
            event_id timeuuid,
            user_id text,
            event_type text,
            book_title text,
            details map<text, text>,
            PRIMARY KEY ((book_id, bucket), event_id)
        ) WITH CLUSTERING ORDER BY (event_id DESC)
    """,
    # Home feed (fan-out on write): one copy of every event per follower of the actor.
    # user_id is the reader who OWNS the feed; actor_id is who did the action.
    "home_feed_by_user": """
        CREATE TABLE IF NOT EXISTS home_feed_by_user (
            user_id text,
            bucket text,
            event_id timeuuid,
            actor_id text,
            actor_username text,
            event_type text,
            book_id text,
            book_title text,
            details map<text, text>,
            PRIMARY KEY ((user_id, bucket), event_id)
        ) WITH CLUSTERING ORDER BY (event_id DESC)
    """,
    "status_history_by_user_book": """
        CREATE TABLE IF NOT EXISTS status_history_by_user_book (
            user_id text,
            book_id text,
            change_id timeuuid,
            from_status text,
            to_status text,
            PRIMARY KEY ((user_id, book_id), change_id)
        ) WITH CLUSTERING ORDER BY (change_id DESC)
    """,
    "daily_event_counts": """
        CREATE TABLE IF NOT EXISTS daily_event_counts (
            event_day text,
            event_type text,
            total counter,
            PRIMARY KEY ((event_day), event_type)
        )
    """,
}


def create_cassandra_schema(session, keyspace, replication=1, reset=False):
    if reset:
        session.execute(f"DROP KEYSPACE IF EXISTS {keyspace}")
    session.execute(
        f"CREATE KEYSPACE IF NOT EXISTS {keyspace} "
        f"WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': {int(replication)}}}"
    )
    session.set_keyspace(keyspace)
    for cql in TABLES.values():
        session.execute(cql)
