import heapq
from datetime import datetime, timedelta, timezone
from itertools import islice

from cassandra.concurrent import execute_concurrent_with_args
from cassandra.query import BatchStatement, BatchType
from cassandra.util import datetime_from_uuid1, uuid_from_time

EVENT_TYPES = (
    "BOOK_ADDED",
    "STATUS_CHANGED",
    "RATING_SUBMITTED",
    "REVIEW_POSTED",
    "BOOK_REMOVED",
    "FOLLOWED",
)

INSERT_BY_USER = (
    "INSERT INTO activity_by_user (user_id, bucket, event_id, event_type, book_id, book_title, details) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)
INSERT_BY_USER_TYPE = (
    "INSERT INTO activity_by_user_and_type (user_id, event_type, bucket, event_id, book_id, book_title, details) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)
INSERT_BY_BOOK = (
    "INSERT INTO activity_by_book (book_id, bucket, event_id, user_id, event_type, book_title, details) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)
INSERT_HISTORY = (
    "INSERT INTO status_history_by_user_book (user_id, book_id, change_id, from_status, to_status) VALUES (?, ?, ?, ?, ?)"
)
INSERT_HOME_FEED = (
    "INSERT INTO home_feed_by_user "
    "(user_id, bucket, event_id, actor_id, actor_username, event_type, book_id, book_title, details) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
COUNTER_UPDATE = "UPDATE daily_event_counts SET total = total + 1 WHERE event_day = ? AND event_type = ?"

SELECT_BY_USER = (
    "SELECT user_id, bucket, event_id, event_type, book_id, book_title, details "
    "FROM activity_by_user WHERE user_id = ? AND bucket = ? LIMIT ?"
)
SELECT_BY_USER_RANGE = (
    "SELECT user_id, bucket, event_id, event_type, book_id, book_title, details "
    "FROM activity_by_user WHERE user_id = ? AND bucket = ? "
    "AND event_id >= minTimeuuid(?) AND event_id <= maxTimeuuid(?)"
)
SELECT_BY_USER_TYPE = (
    "SELECT user_id, event_type, bucket, event_id, book_id, book_title, details "
    "FROM activity_by_user_and_type WHERE user_id = ? AND event_type = ? AND bucket = ? LIMIT ?"
)
SELECT_BY_BOOK = (
    "SELECT book_id, bucket, event_id, user_id, event_type, book_title, details "
    "FROM activity_by_book WHERE book_id = ? AND bucket = ? LIMIT ?"
)
SELECT_HOME_FEED = (
    "SELECT user_id, bucket, event_id, actor_id, actor_username, event_type, book_id, book_title, details "
    "FROM home_feed_by_user WHERE user_id = ? AND bucket = ? LIMIT ?"
)
SELECT_HISTORY = (
    "SELECT user_id, book_id, change_id, from_status, to_status "
    "FROM status_history_by_user_book WHERE user_id = ? AND book_id = ?"
)
SELECT_COUNTS = "SELECT event_type, total FROM daily_event_counts WHERE event_day = ?"


def bucket_for(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m")


def previous_bucket(bucket):
    year, month = (int(part) for part in bucket.split("-"))
    month -= 1
    if month == 0:
        year -= 1
        month = 12
    return f"{year:04d}-{month:02d}"


def recent_buckets(now, count):
    bucket = bucket_for(now)
    out = []
    for _ in range(count):
        out.append(bucket)
        bucket = previous_bucket(bucket)
    return out


def buckets_between(start, end):
    current = bucket_for(end)
    first = bucket_for(start)
    out = []
    while current >= first:
        out.append(current)
        current = previous_bucket(current)
    return out


def describe_event(event):
    title = event.get("book_title") or "a book"
    details = event.get("details") or {}
    kind = event["event_type"]
    if kind == "BOOK_ADDED":
        return f"added \"{title}\" to {details.get('status', 'a list').replace('_', ' ')}"
    if kind == "STATUS_CHANGED":
        return f"moved \"{title}\" to {details.get('to', '').replace('_', ' ')}"
    if kind == "RATING_SUBMITTED":
        return f"rated \"{title}\" {details.get('rating', '?')}/5"
    if kind == "REVIEW_POSTED":
        return f"posted a review of \"{title}\""
    if kind == "BOOK_REMOVED":
        return f"removed \"{title}\" from their shelf"
    if kind == "FOLLOWED":
        return f"started following @{details.get('target_username', details.get('target', '?'))}"
    return kind


class CassandraRepo:
    def __init__(self, session, max_buckets=12):
        self.session = session
        self.max_buckets = max_buckets
        self._prepared = {}

    def _prep(self, cql):
        if cql not in self._prepared:
            self._prepared[cql] = self.session.prepare(cql)
        return self._prepared[cql]

    def _decorate(self, row):
        event = dict(row)
        event["event_time"] = datetime_from_uuid1(event["event_id"]).replace(tzinfo=timezone.utc)
        event["description"] = describe_event(event)
        return event

    def _decorate_feed(self, row):
        """Home feed rows are keyed by the feed owner, but the clients render the event
        like any other timeline: user_id = who did it, plus the usual time and description."""
        event = dict(row)
        event["owner_id"] = event["user_id"]
        event["user_id"] = event["actor_id"]
        event["username"] = event["actor_username"]
        event["event_time"] = datetime_from_uuid1(event["event_id"]).replace(tzinfo=timezone.utc)
        event["description"] = describe_event(event)
        return event

    def log_event(self, user_id, event_type, book_id=None, book_title=None, details=None, at=None):
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown event type: {event_type}")
        at = at or datetime.now(timezone.utc)
        event_id = uuid_from_time(at)
        bucket = bucket_for(at)
        details = {str(k): str(v) for k, v in (details or {}).items()}
        batch = BatchStatement(batch_type=BatchType.LOGGED)
        batch.add(self._prep(INSERT_BY_USER), (user_id, bucket, event_id, event_type, book_id, book_title, details))
        batch.add(self._prep(INSERT_BY_USER_TYPE), (user_id, event_type, bucket, event_id, book_id, book_title, details))
        if book_id:
            batch.add(self._prep(INSERT_BY_BOOK), (book_id, bucket, event_id, user_id, event_type, book_title, details))
        self.session.execute(batch)
        self.session.execute(self._prep(COUNTER_UPDATE), (at.astimezone(timezone.utc).strftime("%Y-%m-%d"), event_type))
        return event_id

    def fan_out_event(
        self, follower_ids, actor_id, actor_username, event_type, book_id=None, book_title=None, details=None, at=None
    ):
        """Integration hook (FR-29, fan-out on write): copy one event into the home feed
        of every follower of the actor. Returns the number of feeds written.

        The copies live in different partitions (one per follower), so they are written
        as concurrent single inserts and not as a batch: a multi-partition batch makes the
        coordinator a bottleneck. All copies share the same timeuuid. Raises RuntimeError if
        any copy fails, so the service reports it; repeating the call is idempotent.
        """
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown event type: {event_type}")
        recipients = list(dict.fromkeys(f for f in follower_ids if f and f != actor_id))
        if not recipients:
            return 0
        at = at or datetime.now(timezone.utc)
        event_id = uuid_from_time(at)
        bucket = bucket_for(at)
        details = {str(k): str(v) for k, v in (details or {}).items()}
        statement = self._prep(INSERT_HOME_FEED)
        params = [
            (follower, bucket, event_id, actor_id, actor_username, event_type, book_id, book_title, details)
            for follower in recipients
        ]
        results = execute_concurrent_with_args(self.session, statement, params, concurrency=50, raise_on_first_error=False)
        failed = [outcome for ok, outcome in results if not ok]
        if failed:
            raise RuntimeError(f"Home feed fan-out failed for {len(failed)} of {len(recipients)} followers: {failed[0]}")
        return len(recipients)

    def home_feed(self, user_id, limit=20, now=None):
        """Integration hook (FR-29): the precomputed feed of the readers this user follows,
        newest first. Reads one monthly partition at a time and stops when it has enough."""
        now = now or datetime.now(timezone.utc)
        statement = self._prep(SELECT_HOME_FEED)
        rows = []
        for bucket in recent_buckets(now, self.max_buckets):
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            rows.extend(self.session.execute(statement, (user_id, bucket, remaining)))
        return [self._decorate_feed(r) for r in rows]

    def log_status_change(self, user_id, book_id, from_status, to_status, at=None):
        at = at or datetime.now(timezone.utc)
        self.session.execute(
            self._prep(INSERT_HISTORY), (user_id, book_id, uuid_from_time(at), from_status or "none", to_status)
        )

    def recent_activity(self, user_id, limit=20, now=None):
        now = now or datetime.now(timezone.utc)
        statement = self._prep(SELECT_BY_USER)
        rows = []
        for bucket in recent_buckets(now, self.max_buckets):
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            rows.extend(self.session.execute(statement, (user_id, bucket, remaining)))
        return [self._decorate(r) for r in rows]

    def activity_between(self, user_id, start, end):
        statement = self._prep(SELECT_BY_USER_RANGE)
        rows = []
        for bucket in buckets_between(start, end):
            rows.extend(self.session.execute(statement, (user_id, bucket, start, end)))
        return [self._decorate(r) for r in rows]

    def activity_by_type(self, user_id, event_type, limit=20, now=None):
        now = now or datetime.now(timezone.utc)
        statement = self._prep(SELECT_BY_USER_TYPE)
        rows = []
        for bucket in recent_buckets(now, self.max_buckets):
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            rows.extend(self.session.execute(statement, (user_id, event_type, bucket, remaining)))
        return [self._decorate(r) for r in rows]

    def activity_for_book(self, book_id, limit=20, now=None):
        now = now or datetime.now(timezone.utc)
        statement = self._prep(SELECT_BY_BOOK)
        rows = []
        for bucket in recent_buckets(now, self.max_buckets):
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            rows.extend(self.session.execute(statement, (book_id, bucket, remaining)))
        return [self._decorate(r) for r in rows]

    def merged_timeline(self, user_ids, limit=20, now=None):
        streams = [self.recent_activity(user_id, limit, now) for user_id in user_ids]
        merged = heapq.merge(*streams, key=lambda e: e["event_time"], reverse=True)
        return list(islice(merged, limit))

    def status_history(self, user_id, book_id):
        rows = self.session.execute(self._prep(SELECT_HISTORY), (user_id, book_id))
        history = []
        for row in rows:
            item = dict(row)
            item["changed_at"] = datetime_from_uuid1(item["change_id"]).replace(tzinfo=timezone.utc)
            history.append(item)
        return history

    def daily_counts(self, day):
        rows = self.session.execute(self._prep(SELECT_COUNTS), (day,))
        return {row["event_type"]: int(row["total"]) for row in rows}

    def counts_last_days(self, days=7, now=None):
        now = now or datetime.now(timezone.utc)
        out = {}
        for offset in range(days):
            day = (now - timedelta(days=offset)).strftime("%Y-%m-%d")
            out[day] = self.daily_counts(day)
        return out
