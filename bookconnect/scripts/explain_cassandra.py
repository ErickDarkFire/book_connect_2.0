from datetime import datetime, timezone

from .. import connections
from ..repositories.cassandra_repo import SELECT_BY_USER, bucket_for


def run():
    session = connections.cassandra_session(True)
    row = session.execute("SELECT user_id, bucket FROM activity_by_user LIMIT 1").one()
    if not row:
        raise SystemExit("Load the data first: python -m bookconnect.data.load_all")
    statement = session.prepare(SELECT_BY_USER)
    for label, args in {
        "Recent events of a user in one monthly partition": (row["user_id"], row["bucket"], 20),
        "Same user, current month partition": (row["user_id"], bucket_for(datetime.now(timezone.utc)), 20),
    }.items():
        result = session.execute(statement, args, trace=True)
        rows = list(result)
        trace = result.get_query_trace()
        print(f"\n{label}\n  rows={len(rows)}  coordinator={trace.coordinator}  duration={trace.duration}")
        for event in trace.events[:8]:
            print(f"    {event.source_elapsed:>6} us  {event.description}")


if __name__ == "__main__":
    run()
