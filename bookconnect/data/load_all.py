import argparse
from datetime import datetime, timedelta, timezone

from .. import connections
from ..config import get_settings
from ..repositories.cassandra_repo import CassandraRepo
from ..repositories.chroma_repo import ChromaRepo
from ..repositories.mongo_repo import MongoRepo, new_id
from ..services.dgraph_adapter import build_dgraph_adapter
from ..services.embeddings import Embedder
from .generate_seed import load_seed


def _moment(now, days_ago, step):
    return now - timedelta(days=days_ago, hours=(step * 7) % 20, minutes=(step * 13) % 60)


def build_mongo_documents(seed, now):
    followers_count, following_count = {}, {}
    for f in seed["follows"]:
        following_count[f["follower_id"]] = following_count.get(f["follower_id"], 0) + 1
        followers_count[f["followee_id"]] = followers_count.get(f["followee_id"], 0) + 1
    users = {}
    for step, u in enumerate(seed["users"]):
        users[u["_id"]] = {
            "_id": u["_id"],
            "username": u["username"],
            "email": u["email"],
            "display_name": u["display_name"],
            "bio": u["bio"],
            "favorite_genres": u["favorite_genres"],
            "preferences": u["preferences"],
            "stats": {
                "books_read": 0,
                "reviews_count": 0,
                "followers_count": followers_count.get(u["_id"], 0),
                "following_count": following_count.get(u["_id"], 0),
            },
            "created_at": _moment(now, u["created_days_ago"], step),
        }
    books = {}
    for b in seed["books"]:
        books[b["_id"]] = {
            "_id": b["_id"],
            "title": b["title"],
            "authors": b["authors"],
            "genres": b["genres"],
            "description": b["description"],
            "published_year": b["published_year"],
            "page_count": b["page_count"],
            "tags": b["tags"],
            "rating_summary": {"avg": 0.0, "count": 0},
        }
    lists = []
    times = {}
    for step, e in enumerate(seed["reading_lists"]):
        added = _moment(now, e["added_days_ago"], step)
        started = _moment(now, e["started_days_ago"], step + 1) if "started_days_ago" in e else None
        finished = _moment(now, e["finished_days_ago"], step + 2) if "finished_days_ago" in e else None
        if started and started <= added:
            started = min(added + timedelta(hours=1), now)
        if finished and finished <= (started or added):
            finished = min((started or added) + timedelta(hours=1), now)
        book = books[e["book_id"]]
        doc = {
            "_id": f"{e['user_id']}|{e['book_id']}",
            "user_id": e["user_id"],
            "book_id": e["book_id"],
            "status": e["status"],
            "added_at": added,
            "updated_at": finished or started or added,
            "book": {"title": book["title"], "authors": book["authors"]},
        }
        if e["status"] == "currently_reading":
            doc["progress_pages"] = max(1, book["page_count"] // 3)
        elif e["status"] == "read":
            doc["progress_pages"] = book["page_count"]
        else:
            doc["progress_pages"] = 0
        if started:
            doc["started_at"] = started
        if finished:
            doc["finished_at"] = finished
        lists.append(doc)
        times[(e["user_id"], e["book_id"])] = finished
    reviews = []
    for step, r in enumerate(seed["reviews"]):
        user = users[r["user_id"]]
        created = _moment(now, r["days_ago"], step + 3)
        finished = times.get((r["user_id"], r["book_id"]))
        if finished and created < finished:
            created = min(finished + timedelta(hours=1), now)
        reviews.append(
            {
                "_id": new_id("rev"),
                "user_id": r["user_id"],
                "book_id": r["book_id"],
                "rating": r["rating"],
                "text": r["text"],
                "user": {"username": user["username"], "display_name": user["display_name"]},
                "created_at": created,
                "updated_at": created,
            }
        )
    return list(users.values()), list(books.values()), lists, reviews


def build_events(seed, lists, reviews, users, now):
    events = []
    history = []
    for doc in lists:
        user_id, book_id, title = doc["user_id"], doc["book_id"], doc["book"]["title"]
        events.append((doc["added_at"], user_id, "BOOK_ADDED", book_id, title, {"status": "want_to_read"}))
        history.append((doc["added_at"], user_id, book_id, None, "want_to_read"))
        if doc["status"] in ("currently_reading", "read"):
            events.append((doc["started_at"], user_id, "STATUS_CHANGED", book_id, title, {"from": "want_to_read", "to": "currently_reading"}))
            history.append((doc["started_at"], user_id, book_id, "want_to_read", "currently_reading"))
        if doc["status"] == "read":
            events.append((doc["finished_at"], user_id, "STATUS_CHANGED", book_id, title, {"from": "currently_reading", "to": "read"}))
            history.append((doc["finished_at"], user_id, book_id, "currently_reading", "read"))
    titles = {d["book_id"]: d["book"]["title"] for d in lists}
    for review in reviews:
        title = titles.get(review["book_id"], "")
        events.append((review["created_at"], review["user_id"], "RATING_SUBMITTED", review["book_id"], title, {"rating": review["rating"]}))
        if review["text"]:
            events.append((review["created_at"] + timedelta(seconds=1), review["user_id"], "REVIEW_POSTED", review["book_id"], title, {"rating": review["rating"]}))
    usernames = {u["_id"]: u["username"] for u in users}
    for step, f in enumerate(seed["follows"]):
        at = _moment(now, f["days_ago"], step)
        events.append((at, f["follower_id"], "FOLLOWED", None, None, {"target": f["followee_id"], "target_username": usernames[f["followee_id"]]}))
    return events, history


def load_all(embedder=None, progress=print):
    settings = get_settings()
    now = datetime.now(timezone.utc)
    seed = load_seed()
    users, books, lists, reviews = build_mongo_documents(seed, now)

    mongo = MongoRepo(connections.mongo_db())
    for collection in (mongo.users, mongo.books, mongo.reading_lists, mongo.reviews):
        collection.delete_many({})
    mongo.users.insert_many(users)
    mongo.books.insert_many(books)
    mongo.reading_lists.insert_many(lists)
    mongo.reviews.insert_many(reviews)
    for book in books:
        mongo.recompute_rating_summary(book["_id"])
    for user in users:
        mongo.refresh_user_stats(user["_id"])
    progress(f"MongoDB: {len(users)} users, {len(books)} books, {len(lists)} list entries, {len(reviews)} reviews")

    cassandra = CassandraRepo(connections.cassandra_session(True), settings.activity_max_buckets)
    tables = (
        "activity_by_user", "activity_by_user_and_type", "activity_by_book", "status_history_by_user_book",
        "daily_event_counts", "home_feed_by_user",
    )
    for table in tables:
        cassandra.session.execute(f"TRUNCATE {table}")
    events, history = build_events(seed, lists, reviews, users, now)
    for at, user_id, kind, book_id, title, details in events:
        cassandra.log_event(user_id, kind, book_id, title, details, at=at)
    for at, user_id, book_id, from_status, to_status in history:
        cassandra.log_status_change(user_id, book_id, from_status, to_status, at=at)
    # Home feed: the same fan-out the service does on every action (FOLLOWED events are not
    # copied, as in BookConnectService.follow). Follower ids come from the seed follows.
    followers_of = {}
    for f in seed["follows"]:
        followers_of.setdefault(f["followee_id"], []).append(f["follower_id"])
    usernames = {u["_id"]: u["username"] for u in users}
    fanned = 0
    for at, user_id, kind, book_id, title, details in events:
        if kind != "FOLLOWED" and followers_of.get(user_id):
            fanned += cassandra.fan_out_event(followers_of[user_id], user_id, usernames[user_id], kind, book_id, title, details, at=at)
    progress(f"Cassandra: {len(events)} events, {len(history)} status changes, {fanned} home feed entries")

    chroma = ChromaRepo(
        connections.chroma_client(),
        embedder or Embedder(settings.embedding_model),
        settings.chroma_books_collection,
        settings.chroma_passages_collection,
    )
    refreshed = mongo.get_books([b["_id"] for b in books])
    existing = chroma.books.get()["ids"]
    if existing:
        chroma.books.delete(ids=existing)
    existing = chroma.passages.get()["ids"]
    if existing:
        chroma.passages.delete(ids=existing)
    chroma.upsert_books(refreshed)
    passages = [
        {
            "id": f"{b['_id']}#description",
            "text": b["description"],
            "metadata": {"kind": "description", "book_id": b["_id"], "title": b["title"]},
        }
        for b in refreshed
    ]
    titles = {b["_id"]: b["title"] for b in refreshed}
    usernames = {u["_id"]: u["username"] for u in users}
    for r in reviews:
        if r["text"]:
            passages.append(
                {
                    "id": r["_id"],
                    "text": r["text"],
                    "metadata": {
                        "kind": "review",
                        "book_id": r["book_id"],
                        "title": titles[r["book_id"]],
                        "username": usernames[r["user_id"]],
                        "rating": r["rating"],
                    },
                }
            )
    chroma.upsert_passages(passages)
    progress(f"ChromaDB: {chroma.counts()['books']} book vectors, {chroma.counts()['passages']} passages")

    dgraph = build_dgraph_adapter(settings)
    if dgraph.enabled:
        from ..schema.dgraph_schema import create_dgraph_schema

        # Same as the other stores: start from an empty graph so the loader is repeatable.
        create_dgraph_schema(connections.dgraph_client(), reset=True)
        for u in users:
            dgraph.upsert_user(u)
        for b in books:
            dgraph.upsert_book(b)
        for f in seed["follows"]:
            dgraph.follow(f["follower_id"], f["followee_id"])
        for r in reviews:
            dgraph.set_like(r["user_id"], r["book_id"], r["rating"], r["created_at"])
        for d in lists:
            at = d.get("finished_at") if d["status"] == "read" else d.get("started_at") or d["added_at"]
            dgraph.set_shelf(d["user_id"], d["book_id"], d["status"], at)
        c = dgraph.counts()
        progress(
            f"Dgraph: {c['users']} users, {c['books']} books, {c['genres']} genres, {c['follows']} follows, "
            f"{c['likes']} likes, {c['has_read']} has_read, {c['currently_reading']} currently_reading, "
            f"{c['wants_to_read']} wants_to_read"
        )
    else:
        progress("Dgraph: skipped (DGRAPH_ENABLED=false); CSVs for Dgraph are in bookconnect/data/seed")


def main():
    parser = argparse.ArgumentParser(description="Load the BookConnect seed dataset into all databases")
    parser.parse_args()
    load_all()


if __name__ == "__main__":
    main()
