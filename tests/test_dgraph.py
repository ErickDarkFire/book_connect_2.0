"""Acceptance tests of the Dgraph part (FR-41 to FR-44; PDF FR-05, FR-12..FR-15,
FR-18, FR-19, FR-21, FR-25..FR-30, FR-32).

They need only Dgraph (docker compose up -d dgraph) and are skipped when it is
not reachable. Every test uses its own random ids and deletes its nodes at the
end, so the development graph is not touched.

The second half drives BookConnectService with the real Dgraph adapter and
in-memory stand-ins for MongoDB, Cassandra and ChromaDB, to check the
integration layer without the other three databases.
"""

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

DGRAPH_HOST = os.getenv("DGRAPH_HOST", "localhost")
DGRAPH_PORT = int(os.getenv("DGRAPH_GRPC_PORT", "9080"))


@pytest.fixture(scope="module")
def graph():
    pydgraph = pytest.importorskip("pydgraph")
    from bookconnect.schema.dgraph_schema import create_dgraph_schema
    from bookconnect.services.dgraph_impl import PyDgraphAdapter

    stub = pydgraph.DgraphClientStub(f"{DGRAPH_HOST}:{DGRAPH_PORT}")
    client = pydgraph.DgraphClient(stub)
    try:
        client.check_version(timeout=3)
    except Exception as exc:  # pragma: no cover - depends on the environment
        stub.close()
        pytest.skip(f"Dgraph not reachable at {DGRAPH_HOST}:{DGRAPH_PORT} ({exc.__class__.__name__})")
    create_dgraph_schema(client, reset=False)
    yield PyDgraphAdapter(client=client)
    stub.close()


@pytest.fixture
def world(graph):
    """Random ids for a small world; everything is removed afterwards."""
    tag = uuid4().hex[:6]
    users = {name: f"usr_t{tag}_{name}" for name in ("ana", "beto", "carla", "dani")}
    books = {name: f"bk_t{tag}_{name}" for name in ("dune", "gone", "hobbit", "found")}
    for name, uid in users.items():
        graph.upsert_user({"_id": uid, "username": f"{name}_{tag}", "display_name": name.title(),
                           "created_at": datetime(2026, 11, 1, tzinfo=timezone.utc)})
    genres = {"dune": ["Sci-Fi"], "gone": ["Mystery", "Thriller"], "hobbit": ["Fantasy"], "found": ["Sci-Fi"]}
    for name, bid in books.items():
        graph.upsert_book({"_id": bid, "title": name.title(), "authors": ["Author"], "genres": genres[name],
                           "published_year": 1965})
    yield users, books
    for uid in users.values():
        graph.delete_user(uid)
    for bid in books.values():
        graph.delete_book(bid)


# ----------------------------------------------------------------- adapter


@pytest.mark.req("FR-41")
def test_follow_unfollow_and_counts(graph, world):
    users, _ = world
    ana, beto, carla = users["ana"], users["beto"], users["carla"]
    graph.follow(ana, beto)
    graph.follow(ana, beto)  # idempotent
    graph.follow(carla, beto)
    assert graph.following(ana) == [beto]
    assert sorted(graph.followers(beto)) == sorted([ana, carla])
    summary = graph.social_summary(beto)
    assert summary["followers_count"] == 2 == len(summary["followers"])
    assert graph.is_following(ana, beto) and not graph.is_following(beto, ana)

    graph.unfollow(ana, beto)
    assert graph.following(ana) == []
    assert graph.social_summary(beto)["followers_count"] == 1
    with pytest.raises(ValueError):
        graph.follow(ana, ana)


@pytest.mark.req("FR-41")
def test_connection_path_and_remove_follows(graph, world):
    users, _ = world
    graph.follow(users["ana"], users["beto"])
    graph.follow(users["beto"], users["carla"])
    path = graph.connection_path(users["ana"], users["carla"])
    assert [p["user_id"] for p in path] == [users["ana"], users["beto"], users["carla"]]
    assert graph.connection_path(users["carla"], users["ana"]) == []

    graph.remove_follows(users["beto"])  # account deactivation (PDF FR-05)
    assert graph.following(users["ana"]) == [] and graph.following(users["beto"]) == []


@pytest.mark.req("FR-42")
def test_likes_edge_keeps_rating_facet(graph, world):
    users, books = world
    ana, dune = users["ana"], books["dune"]
    graph.set_like(ana, dune, 5)
    assert graph.likes_of(ana) == {dune: 5}
    graph.set_like(ana, dune, 3)  # edit rating: same edge, new facet
    assert graph.likes_of(ana) == {dune: 3}
    assert graph.likes_of(ana, min_rating=4) == {}
    graph.set_like(ana, dune, 0)  # review deleted
    assert graph.likes_of(ana) == {}


@pytest.mark.req("FR-43")
def test_shelf_edges_are_exclusive(graph, world):
    users, books = world
    ana, gone = users["ana"], books["gone"]
    graph.set_shelf(ana, gone, "want_to_read")
    assert graph.shelf(ana) == {"want_to_read": [gone], "currently_reading": [], "read": []}
    graph.set_shelf(ana, gone, "currently_reading")
    assert graph.shelf(ana) == {"want_to_read": [], "currently_reading": [gone], "read": []}
    graph.mark_read(ana, gone, datetime(2026, 11, 20, tzinfo=timezone.utc))
    assert graph.shelf(ana) == {"want_to_read": [], "currently_reading": [], "read": [gone]}
    graph.clear_shelf(ana, gone)
    assert graph.shelf(ana) == {"want_to_read": [], "currently_reading": [], "read": []}


@pytest.mark.req("FR-43")
def test_book_node_genres_and_delete_cascade(graph, world):
    users, books = world
    gone = books["gone"]
    node = graph.get_book_node(gone)
    assert node["genres"] == ["Mystery", "Thriller"]
    graph.upsert_book({"_id": gone, "title": "Gone Girl", "authors": ["Gillian Flynn"], "genres": ["Mystery"],
                       "published_year": 2012})
    node = graph.get_book_node(gone)
    assert node["title"] == "Gone Girl" and node["author"] == ["Gillian Flynn"] and node["genres"] == ["Mystery"]

    graph.set_like(users["ana"], gone, 5)
    graph.mark_read(users["ana"], gone)
    graph.delete_book(gone)
    assert graph.get_book_node(gone) is None
    assert graph.likes_of(users["ana"]) == {} and graph.shelf(users["ana"])["read"] == []


@pytest.mark.req("FR-44")
def test_similar_readers_and_recommendations(graph, world):
    users, books = world
    ana, beto, carla, dani = users["ana"], users["beto"], users["carla"], users["dani"]
    dune, gone, hobbit, found = books["dune"], books["gone"], books["hobbit"], books["found"]
    graph.set_like(ana, dune, 5)
    graph.set_like(beto, dune, 4)
    graph.set_like(beto, found, 5)
    graph.set_like(dani, dune, 5)
    graph.set_like(dani, found, 4)
    graph.set_like(dani, hobbit, 5)
    graph.set_like(carla, dune, 2)  # low rating: not a similar reader
    graph.set_like(carla, gone, 5)

    similar = graph.similar_readers(ana)
    assert {r["user_id"] for r in similar} == {beto, dani}
    assert all(r["shared_books"] == 1 for r in similar)

    recs = graph.recommend_books(ana)
    assert [r["book_id"] for r in recs] == [found, hobbit]  # found liked by 2 peers, hobbit by 1
    assert recs[0]["readers"] == 2
    assert gone not in [r["book_id"] for r in recs]

    graph.set_shelf(ana, found, "want_to_read")  # books on the shelf are excluded
    assert [r["book_id"] for r in graph.recommend_books(ana)] == [hobbit]


# ----------------------------------------------------------------- integration layer


class FakeMongo:
    def __init__(self, users, books, with_hooks):
        self.users = {u: {"_id": u, "username": u.split("_")[-1], "display_name": u} for u in users}
        self.books = {b: {"_id": b, "title": b, "authors": ["A"], "genres": ["G"], "published_year": 2000} for b in books}
        self.entries = {}
        self.counter_calls = []
        if with_hooks:
            self.increment_follow_counters = lambda a, b, delta: self.counter_calls.append((a, b, delta))

    def get_user(self, user_id):
        return self.users.get(user_id)

    def get_book(self, book_id):
        return self.books.get(book_id)

    def get_books(self, ids):
        return [self.books[i] for i in ids if i in self.books]

    def upsert_list_entry(self, user_id, book, status):
        key = (user_id, book["_id"])
        previous = self.entries.get(key, {}).get("status")
        now = datetime.now(timezone.utc)
        entry = {"user_id": user_id, "book_id": book["_id"], "status": status, "added_at": now}
        if status == "read":
            entry["finished_at"] = now
        self.entries[key] = entry
        return entry, previous

    def remove_entry(self, user_id, book_id):
        return self.entries.pop((user_id, book_id), None)

    def get_list(self, user_id, status=None):
        return [e for (u, _), e in self.entries.items() if u == user_id and (status is None or e["status"] == status)]

    def refresh_user_stats(self, user_id):
        return {}

    def upsert_review(self, user, book_id, rating, text):
        return {"_id": f"rev_{user['_id']}_{book_id}", "rating": rating, "updated_at": datetime.now(timezone.utc)}, True

    def recompute_rating_summary(self, book_id):
        return {"avg": 0.0, "count": 0}


class FakeCassandra:
    def __init__(self, with_hooks):
        self.events = []
        self.fanned = []
        if with_hooks:
            self.fan_out_event = lambda followers, actor_id, actor_username, event_type, *rest: self.fanned.append(
                (tuple(sorted(followers)), actor_id, event_type)
            )

    def log_event(self, user_id, event_type, book_id=None, book_title=None, details=None, at=None):
        self.events.append((user_id, event_type, book_id))

    def log_status_change(self, *args, **kwargs):
        return None

    def merged_timeline(self, user_ids, limit=20, now=None):
        return [e for e in self.events if e[0] in user_ids][:limit]


class FakeChroma:
    def set_rating_metadata(self, *args):
        return None

    def upsert_passage(self, *args):
        return None

    def delete_passage(self, *args):
        return None


def build(graph, world, with_hooks):
    from bookconnect.services.app_service import BookConnectService

    users, books = world
    mongo = FakeMongo(users.values(), books.values(), with_hooks)
    cassandra = FakeCassandra(with_hooks)
    return BookConnectService(mongo, cassandra, FakeChroma(), dgraph=graph, llm=object())


@pytest.mark.req("FR-41", "FR-46")
def test_service_follow_updates_graph_counters_and_feed(graph, world):
    users, books = world
    svc = build(graph, world, with_hooks=True)
    ana, beto = users["ana"], users["beto"]

    first = svc.follow(ana, beto)
    again = svc.follow(ana, beto)
    assert first["followed"] and not first["already_following"] and again["already_following"]
    assert svc.mongo.counter_calls == [(ana, beto, 1)]  # counted once
    assert [e[1] for e in svc.cassandra.events] == ["FOLLOWED", "FOLLOWED"]  # one event per call, as before
    assert svc.social_summary(beto)["followers_count"] == 1

    svc.add_to_list(beto, books["dune"], "currently_reading")  # fan-out to beto's followers
    assert (tuple([ana]), beto, "BOOK_ADDED") in svc.cassandra.fanned
    assert svc.what_is_reading(ana, beto)["allowed"] is True
    assert svc.what_is_reading(users["carla"], beto)["allowed"] is False

    def broken(*args, **kwargs):
        raise RuntimeError("cassandra down")

    svc.cassandra.log_event = broken  # Cassandra errors on follow reach the caller
    with pytest.raises(RuntimeError):
        svc.follow(users["carla"], beto)
    del svc.cassandra.log_event

    svc.unfollow(ana, beto)
    assert svc.mongo.counter_calls[-1] == (ana, beto, -1)
    assert graph.following(ana) == []
    assert svc.pending_integrations() == [
        {"store": "mongo", "function": "deactivate_user", "params": "(user_id)", "requirements": "FR-05",
         "owner": "Valentina"},
        {"store": "cassandra", "function": "home_feed", "params": "(user_id, limit=20)", "requirements": "FR-32",
         "owner": "Erick"},
    ]


@pytest.mark.req("FR-42", "FR-43", "FR-44", "FR-46")
def test_service_shelf_rating_and_recommendations(graph, world):
    users, books = world
    svc = build(graph, world, with_hooks=False)
    ana, beto = users["ana"], users["beto"]
    dune, found = books["dune"], books["found"]

    result = svc.add_to_list(ana, dune, "want_to_read")
    assert result["sync"]["dgraph"] == "ok"
    svc.add_to_list(ana, dune, "read")
    assert graph.shelf(ana)["read"] == [dune] and graph.shelf(ana)["want_to_read"] == []

    rated = svc.rate_and_review(ana, dune, 5)
    assert rated["sync"]["dgraph"] == "ok" and "cassandra_rating_fanout" not in rated["sync"]
    svc.rate_and_review(beto, dune, 4)
    svc.rate_and_review(beto, found, 5)
    assert [r["user_id"] for r in svc.similar_readers(ana)] == [beto]
    recs = svc.graph_recommendations(ana)
    assert [r["book_id"] for r in recs] == [found] and recs[0]["title"] == found

    svc.remove_from_list(ana, dune)
    assert graph.shelf(ana)["read"] == []
    assert len(svc.pending_integrations()) == 4
