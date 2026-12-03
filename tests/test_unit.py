from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from bookconnect.data.generate_seed import build_seed
from bookconnect.repositories import cassandra_repo as cr
from bookconnect.repositories.chroma_repo import book_metadata, build_where, slug
from bookconnect.repositories.mongo_repo import MongoRepo, summarize_explain
from bookconnect.services import rag


class FakeChroma:
    def __init__(self, rows):
        self.rows = rows

    def retrieve_passages(self, question, k):
        return self.rows


class FakeLLM:
    def __init__(self):
        self.calls = 0

    def generate(self, system, prompt, max_tokens=600):
        self.calls += 1
        return "answer"


def passage(distance, kind="review"):
    return {
        "id": "p1",
        "distance": distance,
        "document": "A passage text",
        "metadata": {"kind": kind, "book_id": "bk_001", "title": "Dune", "username": "ana", "rating": 5},
    }


def test_bucket_helpers():
    moment = datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert cr.bucket_for(moment) == "2026-01"
    assert cr.previous_bucket("2026-01") == "2025-12"
    assert cr.recent_buckets(moment, 3) == ["2026-01", "2025-12", "2025-11"]
    start = datetime(2025, 11, 3, tzinfo=timezone.utc)
    assert cr.buckets_between(start, moment) == ["2026-01", "2025-12", "2025-11"]


def test_describe_event():
    event = {"event_type": "RATING_SUBMITTED", "book_title": "Dune", "details": {"rating": "5"}}
    assert cr.describe_event(event) == 'rated "Dune" 5/5'


def test_chroma_helpers():
    assert slug("Science Fiction") == "science_fiction"
    assert build_where() is None
    assert build_where("Horror") == {"genre_horror": True}
    assert build_where("Horror", 2000, None) == {"$and": [{"genre_horror": True}, {"year": {"$gte": 2000}}]}
    meta = book_metadata({"title": "T", "authors": ["A"], "genres": ["Horror", "Gothic"], "published_year": 2020})
    assert meta["genre_gothic"] is True and meta["primary_genre"] == "Horror"


def test_rag_no_relevant_passages_skips_llm():
    llm = FakeLLM()
    result = rag.answer_question(FakeChroma([passage(0.95)]), "unrelated", llm, 4, 0.75)
    assert result.status == "no_relevant_passages"
    assert result.answer == rag.NO_ANSWER
    assert llm.calls == 0


def test_rag_with_relevant_passages_lists_sources():
    llm = FakeLLM()
    result = rag.answer_question(FakeChroma([passage(0.4), passage(0.9)]), "question", llm, 4, 0.75)
    assert result.used_llm and llm.calls == 1
    assert len(result.sources) == 1 and result.sources[0]["n"] == 1
    assert "Review of" in result.sources[0]["label"]


def test_seed_integrity():
    seed = build_seed()
    user_ids = {u["_id"] for u in seed["users"]}
    book_ids = {b["_id"] for b in seed["books"]}
    assert len(user_ids) == 12 and len(book_ids) == 40
    assert all(e["user_id"] in user_ids and e["book_id"] in book_ids for e in seed["reading_lists"])
    assert all(r["rating"] in (1, 2, 3, 4, 5) for r in seed["reviews"])
    assert len({(e["user_id"], e["book_id"]) for e in seed["reading_lists"]}) == len(seed["reading_lists"])
    assert all(f["follower_id"] != f["followee_id"] for f in seed["follows"])


def test_summarize_explain():
    explain = {
        "queryPlanner": {"winningPlan": {"stage": "FETCH", "inputStage": {"stage": "IXSCAN"}}},
        "executionStats": {"totalKeysExamined": 3, "totalDocsExamined": 3, "nReturned": 3, "executionTimeMillis": 0},
    }
    summary = summarize_explain(explain)
    assert summary["stages"] == ["FETCH", "IXSCAN"] and summary["docs_examined"] == 3


# ------------------------------------------------- integration hooks (fakes, no databases)


class FakeFeedSession:
    """Just enough of a Cassandra session for the home feed: rows by (owner, bucket)."""

    def __init__(self):
        self.rows = {}

    def prepare(self, cql):
        return cql

    def execute(self, statement, params):
        user_id, bucket, limit = params
        rows = sorted(self.rows.get((user_id, bucket), []), key=lambda r: r["event_id"].time, reverse=True)
        return rows[:limit]


@pytest.fixture
def feed_repo(monkeypatch):
    session = FakeFeedSession()
    state = {"fail_for": set()}

    def fake_concurrent(sess, statement, params, concurrency=50, raise_on_first_error=True):
        results = []
        for follower, bucket, event_id, actor_id, actor_username, event_type, book_id, book_title, details in params:
            if follower in state["fail_for"]:
                results.append((False, RuntimeError("write timeout")))
                continue
            row = {
                "user_id": follower, "bucket": bucket, "event_id": event_id, "actor_id": actor_id,
                "actor_username": actor_username, "event_type": event_type, "book_id": book_id,
                "book_title": book_title, "details": details,
            }
            sess.rows.setdefault((follower, bucket), []).append(row)
            results.append((True, None))
        return results

    monkeypatch.setattr(cr, "execute_concurrent_with_args", fake_concurrent)
    repo = cr.CassandraRepo(session, max_buckets=12)
    repo.state = state
    return repo


def test_fan_out_writes_one_copy_per_follower_and_skips_the_actor(feed_repo):
    at = datetime(2026, 11, 24, 18, 0, tzinfo=timezone.utc)
    written = feed_repo.fan_out_event(
        ["usr_a", "usr_b", "usr_a", "usr_actor", ""], "usr_actor", "actor_x", "RATING_SUBMITTED",
        "bk_1", "Dune", {"rating": 5}, at=at,
    )
    assert written == 2
    feed_a = feed_repo.home_feed("usr_a", 20, now=at)
    feed_b = feed_repo.home_feed("usr_b", 20, now=at)
    assert len(feed_a) == len(feed_b) == 1
    assert feed_a[0]["event_id"] == feed_b[0]["event_id"]  # same timeuuid in every copy
    assert feed_repo.home_feed("usr_actor", 20, now=at) == []
    assert feed_repo.fan_out_event([], "usr_actor", "actor_x", "BOOK_ADDED", at=at) == 0


def test_home_feed_is_newest_first_across_months_and_shows_the_actor(feed_repo):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    feed_repo.fan_out_event(["usr_a"], "usr_x", "xena", "BOOK_ADDED", "bk_1", "Dune", {"status": "read"}, at=now - timedelta(days=75))
    feed_repo.fan_out_event(["usr_a"], "usr_y", "yara", "RATING_SUBMITTED", "bk_1", "Dune", {"rating": 4}, at=now - timedelta(days=40))
    feed_repo.fan_out_event(["usr_a"], "usr_x", "xena", "REVIEW_POSTED", "bk_1", "Dune", {"rating": 5}, at=now - timedelta(days=1))
    feed = feed_repo.home_feed("usr_a", 20, now=now)
    assert [e["event_type"] for e in feed] == ["REVIEW_POSTED", "RATING_SUBMITTED", "BOOK_ADDED"]
    assert [e["user_id"] for e in feed] == ["usr_x", "usr_y", "usr_x"]  # clients show who did it
    assert feed[0]["username"] == "xena" and feed[0]["owner_id"] == "usr_a"
    assert feed[1]["description"] == 'rated "Dune" 4/5'
    assert [e["event_type"] for e in feed_repo.home_feed("usr_a", 2, now=now)] == ["REVIEW_POSTED", "RATING_SUBMITTED"]


def test_fan_out_reports_failures_and_rejects_unknown_types(feed_repo):
    at = datetime(2026, 11, 24, tzinfo=timezone.utc)
    feed_repo.state["fail_for"].add("usr_b")
    with pytest.raises(RuntimeError, match="1 of 2"):
        feed_repo.fan_out_event(["usr_a", "usr_b"], "usr_x", "xena", "BOOK_ADDED", at=at)
    assert len(feed_repo.home_feed("usr_a", 5, now=at)) == 1  # the healthy copy was still written
    with pytest.raises(ValueError):
        feed_repo.fan_out_event(["usr_a"], "usr_x", "xena", "NOT_AN_EVENT", at=at)


class RecordingUsers:
    def __init__(self, existing=("usr_a", "usr_b")):
        self.existing = set(existing)
        self.updates = []

    def update_one(self, filt, update, **kwargs):
        self.updates.append((filt, update))
        return SimpleNamespace(matched_count=1 if filt["_id"] in self.existing else 0)

    def find_one_and_update(self, filt, update, **kwargs):
        self.updates.append((filt, update))
        return {"_id": filt["_id"], "active": False} if filt["_id"] in self.existing else None

    def count_documents(self, filt):
        return 3


def mongo_with(users):
    other = RecordingUsers()
    return MongoRepo(SimpleNamespace(users=users, books=other, reading_lists=other, reviews=other))


def test_follow_counters_update_both_profiles_atomically_and_never_go_negative():
    users = RecordingUsers()
    repo = mongo_with(users)
    outcome = repo.increment_follow_counters("usr_a", "usr_b", 1)
    assert outcome == {"follower_updated": True, "followee_updated": True}
    (f1, u1), (f2, u2) = users.updates
    assert f1 == {"_id": "usr_a"} and "stats.following_count" in u1[0]["$set"]
    assert f2 == {"_id": "usr_b"} and "stats.followers_count" in u2[0]["$set"]
    expression = u1[0]["$set"]["stats.following_count"]
    assert expression == {"$max": [0, {"$add": [{"$ifNull": ["$stats.following_count", 0]}, 1]}]}
    assert repo.increment_follow_counters("usr_a", "usr_missing", -1)["followee_updated"] is False
    users.updates.clear()
    assert repo.increment_follow_counters("usr_a", "usr_a", 1)["follower_updated"] is False  # nobody follows themselves
    assert repo.increment_follow_counters("usr_a", "usr_b", 0)["follower_updated"] is False
    assert users.updates == []


def test_refresh_user_stats_keeps_the_follow_counters():
    users = RecordingUsers()
    repo = mongo_with(users)
    assert repo.refresh_user_stats("usr_a") == {"books_read": 3, "reviews_count": 3}
    (_, update), = users.updates
    assert update == {"$set": {"stats.books_read": 3, "stats.reviews_count": 3}}  # not a whole "stats" object


def test_deactivate_user_flags_the_account_and_keeps_the_first_date():
    users = RecordingUsers()
    repo = mongo_with(users)
    assert repo.deactivate_user("usr_a")["active"] is False
    assert repo.deactivate_user("usr_missing") is None
    (_, pipeline), _ = users.updates
    assert pipeline[0]["$set"]["active"] is False
    assert pipeline[0]["$set"]["deactivated_at"] == {"$ifNull": ["$deactivated_at", "$$NOW"]}


class GraphForDeactivation:
    enabled = True

    def __init__(self, fail=False):
        self.fail, self.removed = fail, []

    def followers(self, user_id):
        return ["usr_f1", "usr_f2"]

    def following(self, user_id):
        return ["usr_t1"]

    def remove_follows(self, user_id):
        if self.fail:
            raise RuntimeError("dgraph down")
        self.removed.append(user_id)


class MongoForDeactivation:
    def __init__(self):
        self.deactivated, self.counter_calls = [], []

    def get_user(self, user_id):
        return {"_id": user_id, "username": "x"}

    def deactivate_user(self, user_id):
        self.deactivated.append(user_id)

    def increment_follow_counters(self, follower_id, followee_id, delta):
        self.counter_calls.append((follower_id, followee_id, delta))


def service_for_deactivation(graph):
    from bookconnect.services.app_service import BookConnectService

    mongo = MongoForDeactivation()
    return BookConnectService(mongo, object(), object(), dgraph=graph, llm=object()), mongo


def test_service_deactivate_user_removes_edges_and_corrects_counters():
    graph = GraphForDeactivation()
    svc, mongo = service_for_deactivation(graph)
    result = svc.deactivate_user("usr_x")
    assert result["deactivated"] is True and result["sync"]["dgraph"] == "ok"
    assert mongo.deactivated == ["usr_x"] and graph.removed == ["usr_x"]
    assert sorted(mongo.counter_calls) == [("usr_f1", "usr_x", -1), ("usr_f2", "usr_x", -1), ("usr_x", "usr_t1", -1)]


def test_service_deactivate_user_leaves_counters_alone_if_dgraph_fails():
    graph = GraphForDeactivation(fail=True)
    svc, mongo = service_for_deactivation(graph)
    result = svc.deactivate_user("usr_x")
    assert result["sync"]["dgraph"].startswith("error") and mongo.counter_calls == []
