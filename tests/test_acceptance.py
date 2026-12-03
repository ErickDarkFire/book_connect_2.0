from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pymongo.errors import WriteError

from bookconnect.config import get_settings
from bookconnect.data.catalog import BOOKS
from bookconnect.services import rag


def new_book(svc, title=None, genres=None, pages=200, year=2001):
    title = title or f"Test Book {uuid4().hex[:8]}"
    return svc.add_book(
        title, ["Test Author"], genres or ["Fantasy"],
        "A test description long enough to pass the schema validation rules.", year, pages,
    )["book"]


def ids():
    return f"usr_{uuid4().hex[:8]}"


@pytest.mark.req("FR-01")
def test_create_user_unique_username_and_email(svc, make_user):
    first = make_user()
    assert first["_id"].startswith("usr_")
    with pytest.raises(ValueError):
        svc.create_user(first["username"], "other_" + first["email"], "Dup")
    with pytest.raises(ValueError):
        svc.create_user("x" + first["username"], first["email"], "Dup")


@pytest.mark.req("FR-02")
def test_get_profile_by_id_and_username(svc, make_user):
    user = make_user()
    assert svc.get_user(user["_id"])["username"] == user["username"]
    assert svc.mongo.get_user_by_username(user["username"])["_id"] == user["_id"]


@pytest.mark.req("FR-03")
def test_update_profile_and_propagate_display_name(svc, make_user, catalog):
    user = make_user()
    svc.rate_and_review(user["_id"], catalog["Dune"]["_id"], 4, "")
    updated = svc.update_user(user["_id"], display_name="New Name", bio="New bio", favorite_genres=["Fantasy"], theme="dark")
    assert updated["display_name"] == "New Name" and updated["bio"] == "New bio"
    assert updated["preferences"]["theme"] == "dark"
    review = svc.mongo.get_review(user["_id"], catalog["Dune"]["_id"])
    assert review["user"]["display_name"] == "New Name"


@pytest.mark.req("FR-04")
def test_delete_user_cascades(svc, make_user):
    user, other, book = make_user(), make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "read")
    svc.rate_and_review(user["_id"], book["_id"], 5, "Great")
    svc.rate_and_review(other["_id"], book["_id"], 3, "")
    outcome = svc.delete_user(user["_id"])
    assert outcome["user_deleted"] == 1 and outcome["lists_deleted"] == 1 and outcome["reviews_deleted"] == 1
    assert svc.mongo.get_user(user["_id"]) is None
    assert svc.mongo.get_book(book["_id"])["rating_summary"] == {"avg": 3.0, "count": 1}


@pytest.mark.req("FR-05")
def test_add_book(svc):
    book = new_book(svc)
    stored = svc.mongo.get_book(book["_id"])
    assert stored["title"] == book["title"]
    assert stored["rating_summary"] == {"avg": 0.0, "count": 0}


@pytest.mark.req("FR-06")
def test_update_book_propagates_title(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "want_to_read")
    svc.update_book(book["_id"], title="Renamed " + book["title"])
    entry = svc.mongo.get_list_entry(user["_id"], book["_id"])
    assert entry["book"]["title"].startswith("Renamed ")


@pytest.mark.req("FR-07")
def test_delete_book_cascades(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "read")
    svc.rate_and_review(user["_id"], book["_id"], 4, "Fine")
    svc.delete_book(book["_id"])
    assert svc.mongo.get_book(book["_id"]) is None
    assert svc.mongo.reading_lists.count_documents({"book_id": book["_id"]}) == 0
    assert svc.mongo.reviews.count_documents({"book_id": book["_id"]}) == 0


@pytest.mark.req("FR-08", "FR-10")
def test_add_to_shelf_and_list_by_status(svc, make_user):
    user = make_user()
    a, b, c = new_book(svc), new_book(svc), new_book(svc)
    svc.add_to_list(user["_id"], a["_id"], "want_to_read")
    svc.add_to_list(user["_id"], b["_id"], "currently_reading")
    svc.add_to_list(user["_id"], c["_id"], "want_to_read")
    svc.add_to_list(user["_id"], c["_id"], "want_to_read")
    assert svc.mongo.reading_lists.count_documents({"user_id": user["_id"]}) == 3
    wanted = svc.get_list(user["_id"], "want_to_read")
    assert {e["book_id"] for e in wanted} == {a["_id"], c["_id"]}
    assert wanted[0]["updated_at"] >= wanted[1]["updated_at"]


@pytest.mark.req("FR-09")
def test_status_change_sets_dates(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "want_to_read")
    started = svc.add_to_list(user["_id"], book["_id"], "currently_reading")["entry"]
    assert started["started_at"] and "finished_at" not in started
    finished = svc.add_to_list(user["_id"], book["_id"], "read")["entry"]
    assert finished["finished_at"] and finished["started_at"]


@pytest.mark.req("FR-11")
def test_remove_from_shelf(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "want_to_read")
    assert svc.remove_from_list(user["_id"], book["_id"])["removed"] is True
    assert svc.mongo.get_list_entry(user["_id"], book["_id"]) is None


@pytest.mark.req("FR-12")
def test_progress_capped_by_pages(svc, make_user):
    user, book = make_user(), new_book(svc, pages=150)
    svc.add_to_list(user["_id"], book["_id"], "currently_reading")
    assert svc.update_progress(user["_id"], book["_id"], 10**6)["progress_pages"] == 150
    assert svc.update_progress(user["_id"], book["_id"], 40)["progress_pages"] == 40


@pytest.mark.req("FR-13", "FR-23")
def test_one_review_per_user_and_rating_range(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.rate_and_review(user["_id"], book["_id"], 3, "")
    result = svc.rate_and_review(user["_id"], book["_id"], 5, "Changed my mind")
    assert result["created"] is False
    assert svc.mongo.reviews.count_documents({"user_id": user["_id"], "book_id": book["_id"]}) == 1
    assert svc.mongo.get_review(user["_id"], book["_id"])["rating"] == 5
    with pytest.raises(ValueError):
        svc.rate_and_review(user["_id"], book["_id"], 6, "")


@pytest.mark.req("FR-14", "FR-15")
def test_review_listing_filters_and_paging(svc, make_user):
    book = new_book(svc)
    reviewer = make_user()
    users = [make_user() for _ in range(3)]
    for u, rating in zip(users, (2, 4, 5)):
        svc.rate_and_review(u["_id"], book["_id"], rating, f"rating {rating}")
    assert {r["rating"] for r in svc.reviews_for_book(book["_id"], min_rating=4)} == {4, 5}
    page_one = svc.reviews_for_book(book["_id"], limit=1, skip=0)
    page_two = svc.reviews_for_book(book["_id"], limit=1, skip=1)
    assert len(page_one) == 1 and len(page_two) == 1 and page_one[0]["_id"] != page_two[0]["_id"]
    other = new_book(svc)
    svc.rate_and_review(reviewer["_id"], book["_id"], 3, "a")
    svc.rate_and_review(reviewer["_id"], other["_id"], 4, "b")
    mine = svc.mongo.reviews_by_user(reviewer["_id"])
    assert len(mine) == 2 and mine[0]["created_at"] >= mine[1]["created_at"]


@pytest.mark.req("FR-16", "FR-17")
def test_rating_summary_and_distribution(svc, make_user):
    book = new_book(svc)
    a, b = make_user(), make_user()
    svc.rate_and_review(a["_id"], book["_id"], 5, "")
    svc.rate_and_review(b["_id"], book["_id"], 3, "")
    assert svc.mongo.get_book(book["_id"])["rating_summary"] == {"avg": 4.0, "count": 2}
    assert svc.mongo.rating_distribution(book["_id"]) == {1: 0, 2: 0, 3: 1, 4: 0, 5: 1}
    svc.delete_review(b["_id"], book["_id"])
    assert svc.mongo.get_book(book["_id"])["rating_summary"] == {"avg": 5.0, "count": 1}


@pytest.mark.req("FR-18")
def test_top_rated_books_by_genre(svc, make_user):
    genre = "Zz" + uuid4().hex[:6]
    low, high = new_book(svc, genres=[genre]), new_book(svc, genres=[genre])
    a, b = make_user(), make_user()
    svc.rate_and_review(a["_id"], low["_id"], 2, "")
    svc.rate_and_review(a["_id"], high["_id"], 5, "")
    svc.rate_and_review(b["_id"], high["_id"], 4, "")
    rows = svc.mongo.top_rated_books(genre, 1, 10)
    assert [r["_id"] for r in rows] == [high["_id"], low["_id"]]
    assert rows[0]["avg"] == 4.5 and rows[0]["count"] == 2


@pytest.mark.req("FR-19")
def test_shelf_statistics(svc, make_user):
    user = make_user()
    a, b, c = new_book(svc, pages=100), new_book(svc, pages=250), new_book(svc)
    svc.add_to_list(user["_id"], a["_id"], "read")
    svc.add_to_list(user["_id"], b["_id"], "read")
    svc.add_to_list(user["_id"], c["_id"], "want_to_read")
    stats = svc.shelf_stats(user["_id"])
    assert stats["by_status"] == {"want_to_read": 1, "currently_reading": 0, "read": 2}
    assert stats["pages_read"] == 350
    assert stats["top_genres"][0]["genre"] == "Fantasy"


@pytest.mark.req("FR-20")
def test_genre_popularity(svc, make_user):
    genre = "Yy" + uuid4().hex[:6]
    user = make_user()
    book = new_book(svc, genres=[genre])
    svc.add_to_list(user["_id"], book["_id"], "read")
    row = next(r for r in svc.mongo.genre_popularity(200) if r["genre"] == genre)
    assert row["entries"] == 1 and row["readers"] == 1 and row["finished"] == 1


@pytest.mark.req("FR-21")
def test_keyword_search(svc, catalog):
    rows = svc.mongo.search_text("Kleppmann", 5)
    assert rows and rows[0]["title"] == "Designing Data-Intensive Applications"


@pytest.mark.req("FR-22")
def test_also_read(svc, make_user):
    x, y = new_book(svc), new_book(svc)
    a, b = make_user(), make_user()
    for user in (a, b):
        svc.add_to_list(user["_id"], x["_id"], "read")
    svc.add_to_list(a["_id"], y["_id"], "read")
    rows = svc.mongo.also_read(x["_id"], 5)
    assert any(r["book_id"] == y["_id"] and r["readers"] == 1 for r in rows)


@pytest.mark.req("FR-23")
def test_schema_validation_rejects_invalid_documents(svc, make_user):
    user, book = make_user(), new_book(svc)
    now = datetime.now(timezone.utc)
    with pytest.raises(WriteError):
        svc.mongo.reviews.insert_one({
            "_id": "rev_bad00001", "user_id": user["_id"], "book_id": book["_id"], "rating": 6,
            "created_at": now, "updated_at": now, "user": {"username": user["username"]},
        })
    with pytest.raises(WriteError):
        svc.mongo.reading_lists.insert_one({
            "_id": "x|y", "user_id": user["_id"], "book_id": book["_id"], "status": "paused",
            "added_at": now, "updated_at": now, "book": {"title": "T", "authors": ["A"]},
        })
    with pytest.raises(WriteError):
        svc.mongo.users.insert_one({
            "_id": "usr_bad00001", "username": "baduser", "email": "not-an-email",
            "display_name": "Bad", "created_at": now,
        })


@pytest.mark.req("FR-24", "FR-30")
def test_events_and_status_history(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "want_to_read")
    svc.add_to_list(user["_id"], book["_id"], "currently_reading")
    svc.add_to_list(user["_id"], book["_id"], "read")
    svc.rate_and_review(user["_id"], book["_id"], 4, "Nice")
    svc.remove_from_list(user["_id"], book["_id"])
    types = {e["event_type"] for e in svc.timeline(user["_id"], 20)}
    assert {"BOOK_ADDED", "STATUS_CHANGED", "RATING_SUBMITTED", "REVIEW_POSTED", "BOOK_REMOVED"} <= types
    history = svc.cassandra.status_history(user["_id"], book["_id"])
    assert [h["to_status"] for h in history] == ["read", "currently_reading", "want_to_read"]
    assert history[-1]["from_status"] == "none"


@pytest.mark.req("FR-25")
def test_recent_events_across_buckets(svc):
    user_id, now = ids(), datetime.now(timezone.utc)
    for i in range(25):
        svc.cassandra.log_event(user_id, "BOOK_ADDED", "bk_x", "Title", {"n": i}, at=now - timedelta(days=i * 3, minutes=i))
    events = svc.cassandra.recent_activity(user_id, 20)
    assert len(events) == 20
    times = [e["event_time"] for e in events]
    assert times == sorted(times, reverse=True)
    assert len({e["bucket"] for e in events}) >= 2


@pytest.mark.req("FR-26")
def test_events_by_type(svc):
    user_id, now = ids(), datetime.now(timezone.utc)
    svc.cassandra.log_event(user_id, "BOOK_ADDED", "bk_x", "T", {}, at=now)
    svc.cassandra.log_event(user_id, "RATING_SUBMITTED", "bk_x", "T", {"rating": 5}, at=now - timedelta(days=1))
    svc.cassandra.log_event(user_id, "RATING_SUBMITTED", "bk_y", "U", {"rating": 3}, at=now - timedelta(days=2))
    rows = svc.cassandra.activity_by_type(user_id, "RATING_SUBMITTED", 10)
    assert len(rows) == 2 and {r["event_type"] for r in rows} == {"RATING_SUBMITTED"}


@pytest.mark.req("FR-27")
def test_events_in_date_range(svc):
    user_id, now = ids(), datetime.now(timezone.utc)
    for days in (1, 5, 10, 40, 70):
        svc.cassandra.log_event(user_id, "BOOK_ADDED", "bk_x", "T", {}, at=now - timedelta(days=days))
    rows = svc.cassandra.activity_between(user_id, now - timedelta(days=12), now)
    assert len(rows) == 3


@pytest.mark.req("FR-28")
def test_activity_for_book(svc, make_user):
    book, a, b = new_book(svc), make_user(), make_user()
    svc.rate_and_review(a["_id"], book["_id"], 4, "")
    svc.rate_and_review(b["_id"], book["_id"], 5, "")
    users = {e["user_id"] for e in svc.cassandra.activity_for_book(book["_id"], 10)}
    assert users == {a["_id"], b["_id"]}


@pytest.mark.req("FR-29")
def test_merged_timeline(svc):
    a, b, now = ids(), ids(), datetime.now(timezone.utc)
    for i in range(4):
        svc.cassandra.log_event(a, "BOOK_ADDED", "bk_x", "T", {}, at=now - timedelta(hours=2 * i))
        svc.cassandra.log_event(b, "BOOK_ADDED", "bk_y", "U", {}, at=now - timedelta(hours=2 * i + 1))
    merged = svc.cassandra.merged_timeline([a, b], 5)
    times = [e["event_time"] for e in merged]
    assert len(merged) == 5 and times == sorted(times, reverse=True)
    assert {e["user_id"] for e in merged} == {a, b}


@pytest.mark.req("FR-31")
def test_daily_counts(svc):
    day = datetime(2020, 1, 15, 12, tzinfo=timezone.utc)
    user_id = ids()
    for _ in range(3):
        svc.cassandra.log_event(user_id, "BOOK_ADDED", "bk_x", "T", {}, at=day)
    for _ in range(2):
        svc.cassandra.log_event(user_id, "RATING_SUBMITTED", "bk_x", "T", {}, at=day)
    assert svc.cassandra.daily_counts("2020-01-15") == {"BOOK_ADDED": 3, "RATING_SUBMITTED": 2}


@pytest.mark.req("FR-32")
def test_book_embedded_with_cosine(svc, catalog):
    dune = catalog["Dune"]
    assert svc.chroma.has_book(dune["_id"])
    assert (svc.chroma.books.metadata or {}).get("hnsw:space") == "cosine"
    assert get_settings().embedding_model == "all-MiniLM-L6-v2"


@pytest.mark.req("FR-33")
def test_semantic_search(svc, catalog):
    rows = svc.chroma.search("a mystery with an unexpected ending", 3)
    titles = {r["metadata"]["title"] for r in rows}
    assert titles & {"The Murder of Roger Ackroyd", "And Then There Were None", "Gone Girl"}
    assert all(0.0 <= r["similarity"] <= 1.0 for r in rows)


@pytest.mark.req("FR-34")
def test_semantic_search_filters(svc, catalog):
    rows = svc.chroma.search("a haunted place full of dread", 5, genre="Horror", year_from=2000)
    assert rows and all(r["metadata"]["year"] >= 2000 and r["metadata"]["genre_horror"] for r in rows)
    assert {r["metadata"]["title"] for r in rows} == {"Mexican Gothic"}


@pytest.mark.req("FR-35")
def test_similar_books(svc, catalog):
    dune = catalog["Dune"]
    rows = svc.chroma.similar_to(dune["_id"], 5)
    ranking = ", ".join(f"{r['metadata']['title']} ({r['distance']})" for r in rows)
    assert len(rows) == 5, ranking
    assert dune["_id"] not in [r["id"] for r in rows], ranking
    assert any(r["metadata"].get("genre_science_fiction") for r in rows), ranking


@pytest.mark.req("FR-36")
def test_recommendations_exclude_shelf(svc, make_user, catalog):
    user = make_user()
    liked = [catalog["Dune"], catalog["Project Hail Mary"]]
    for book in liked:
        svc.add_to_list(user["_id"], book["_id"], "read")
        svc.rate_and_review(user["_id"], book["_id"], 5, "")
    rows = svc.recommendations(user["_id"], 5)
    shelf = {b["_id"] for b in liked}
    assert rows and not ({r["book_id"] for r in rows} & shelf)


@pytest.mark.req("FR-37")
def test_review_passage_lifecycle(svc, make_user, catalog):
    user = make_user()
    result = svc.rate_and_review(user["_id"], catalog["The Hobbit"]["_id"], 5, "A cozy adventure with dragons and riddles.")
    review_id = result["review"]["_id"]
    assert svc.chroma.passages.get(ids=[review_id])["ids"] == [review_id]
    svc.delete_review(user["_id"], catalog["The Hobbit"]["_id"])
    assert svc.chroma.passages.get(ids=[review_id])["ids"] == []


@pytest.mark.req("FR-38")
def test_rag_answers_with_sources(svc, catalog, fake_llm):
    result = svc.ask("Which book is about a detective in a quiet village?")
    assert result.used_llm and len(fake_llm.calls) == 1
    assert "[1]" in fake_llm.calls[0][1]
    assert result.sources and all(s["label"] for s in result.sources)


@pytest.mark.req("FR-39")
def test_rag_no_relevant_passages(svc, catalog, fake_llm):
    result = svc.ask("How do I change a flat tire on my car?")
    assert result.answer == rag.NO_ANSWER and result.sources == []
    assert fake_llm.calls == []


@pytest.mark.req("FR-40")
def test_delete_book_removes_vectors(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.rate_and_review(user["_id"], book["_id"], 4, "Some review text to embed.")
    assert svc.chroma.has_book(book["_id"])
    svc.delete_book(book["_id"])
    assert not svc.chroma.has_book(book["_id"])
    assert svc.chroma.passages.get(where={"book_id": book["_id"]})["ids"] == []


@pytest.mark.req("FR-45")
def test_same_ids_across_databases(svc, make_user):
    user, book = make_user(), new_book(svc)
    svc.add_to_list(user["_id"], book["_id"], "want_to_read")
    assert svc.mongo.get_user(user["_id"]) and svc.mongo.get_book(book["_id"])
    assert any(e["book_id"] == book["_id"] for e in svc.cassandra.recent_activity(user["_id"], 5))
    assert svc.chroma.has_book(book["_id"])


@pytest.mark.req("FR-46")
def test_sync_report_and_failure_isolation(svc, make_user, monkeypatch):
    user, book = make_user(), new_book(svc)
    normal = svc.rate_and_review(user["_id"], book["_id"], 4, "Good one")
    assert all(state == "ok" for state in normal["sync"].values())

    def broken(*args, **kwargs):
        raise RuntimeError("cassandra down")

    monkeypatch.setattr(svc.cassandra, "log_event", broken)
    failed = svc.rate_and_review(user["_id"], book["_id"], 5, "Better")
    assert failed["sync"]["cassandra_rating"].startswith("error")
    assert svc.mongo.get_review(user["_id"], book["_id"])["rating"] == 5


@pytest.mark.req("FR-49")
def test_settings_from_environment(monkeypatch):
    monkeypatch.setenv("MONGO_DB", "from_env_db")
    monkeypatch.setenv("CASSANDRA_HOSTS", "10.0.0.1,10.0.0.2")
    settings = get_settings()
    assert settings.mongo_db == "from_env_db" and settings.cassandra_hosts == ("10.0.0.1", "10.0.0.2")


@pytest.mark.req("FR-50")
def test_schema_scripts_are_idempotent(svc, make_user):
    from bookconnect.schema.create_all import create_all

    user = make_user()
    create_all(reset=False)
    create_all(reset=False)
    assert svc.mongo.get_user(user["_id"]) is not None


# Integration hooks. They back FR-29 (home feed) and the MongoDB side of FR-41 (follower counters,
# account deactivation); the Dgraph side of FR-41 is tested in tests/test_dgraph.py, so the
# MongoDB tests are not tagged and do not change the status of that requirement.


@pytest.mark.req("FR-29")
def test_home_feed_fan_out(svc):
    actor, a, b, stranger = ids(), ids(), ids(), ids()
    now = datetime.now(timezone.utc)
    svc.cassandra.fan_out_event([a, b, actor], actor, "actor_x", "BOOK_ADDED", "bk_x", "T1", {"status": "read"}, at=now - timedelta(days=75))
    svc.cassandra.fan_out_event([a, b], actor, "actor_x", "RATING_SUBMITTED", "bk_x", "T1", {"rating": 5}, at=now - timedelta(minutes=2))
    svc.cassandra.fan_out_event([a], actor, "actor_x", "REVIEW_POSTED", "bk_x", "T1", {"rating": 5}, at=now - timedelta(minutes=1))
    feed_a = svc.cassandra.home_feed(a, 20)
    assert [e["event_type"] for e in feed_a] == ["REVIEW_POSTED", "RATING_SUBMITTED", "BOOK_ADDED"]  # two months
    assert all(e["user_id"] == actor and e["username"] == "actor_x" for e in feed_a)
    assert len(svc.cassandra.home_feed(b, 20)) == 2
    assert [e["event_type"] for e in svc.cassandra.home_feed(a, 2)] == ["REVIEW_POSTED", "RATING_SUBMITTED"]
    assert svc.cassandra.home_feed(actor, 20) == []
    assert svc.cassandra.home_feed(stranger, 20) == []


def test_no_integration_hook_is_pending(svc):
    assert svc.pending_integrations() == []


def test_follow_counters_survive_stats_refresh(svc, make_user):
    a, b = make_user(), make_user()
    svc.mongo.increment_follow_counters(a["_id"], b["_id"], 1)
    assert svc.mongo.get_user(a["_id"])["stats"]["following_count"] == 1
    assert svc.mongo.get_user(b["_id"])["stats"]["followers_count"] == 1
    svc.mongo.refresh_user_stats(a["_id"])  # runs on every shelf and review action
    assert svc.mongo.get_user(a["_id"])["stats"]["following_count"] == 1
    svc.mongo.increment_follow_counters(a["_id"], b["_id"], -1)
    svc.mongo.increment_follow_counters(a["_id"], b["_id"], -1)  # a repeated unfollow cannot go below zero
    assert svc.mongo.get_user(a["_id"])["stats"]["following_count"] == 0
    assert svc.mongo.get_user(b["_id"])["stats"]["followers_count"] == 0


def test_deactivate_user_flags_account(svc, make_user):
    user = make_user()
    outcome = svc.deactivate_user(user["_id"])
    assert outcome["deactivated"] is True and outcome["sync"]["dgraph"] == "ok"
    stored = svc.mongo.get_user(user["_id"])
    assert stored["active"] is False and stored["deactivated_at"]
    svc.deactivate_user(user["_id"])
    assert svc.mongo.get_user(user["_id"])["deactivated_at"] == stored["deactivated_at"]
    assert user["_id"] not in {u["_id"] for u in svc.mongo.list_users(1000)}
    assert user["_id"] in {u["_id"] for u in svc.mongo.list_users(1000, include_inactive=True)}


@pytest.mark.req("FR-51")
def test_zz_seed_loader():
    from bookconnect import connections
    from bookconnect.data.load_all import load_all
    from bookconnect.repositories.cassandra_repo import CassandraRepo
    from bookconnect.repositories.mongo_repo import MongoRepo
    from bookconnect.services.app_service import build_service

    load_all(progress=lambda *_: None)
    mongo = MongoRepo(connections.mongo_db())
    assert mongo.users.count_documents({}) == 12
    assert mongo.books.count_documents({}) == 40
    assert mongo.reading_lists.count_documents({}) == 132
    assert mongo.reviews.count_documents({}) == 55
    service = build_service()
    assert service.chroma.counts()["books"] == 40
    assert len(service.cassandra.recent_activity("usr_001", 5)) == 5
    assert len(BOOKS) == 40
