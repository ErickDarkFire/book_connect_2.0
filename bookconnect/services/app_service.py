import logging

from ..config import get_settings
from ..repositories.mongo_repo import STATUSES
from .dgraph_adapter import build_dgraph_adapter
from .llm import AnthropicLLM
from .rag import answer_question

log = logging.getLogger(__name__)


class NotFound(LookupError):
    pass


# Functions the integration layer calls only when the owning repository
# implements them (Intermediate Revision, section 1.2). Until then the step is
# skipped and listed by BookConnectService.pending_integrations().
OPTIONAL_HOOKS = (
    ("mongo", "increment_follow_counters", "(follower_id, followee_id, delta)", "FR-25, FR-26", "Valentina"),
    ("mongo", "deactivate_user", "(user_id)", "FR-05", "Valentina"),
    ("cassandra", "fan_out_event",
     "(follower_ids, actor_id, actor_username, event_type, book_id=None, book_title=None, details=None, at=None)",
     "FR-32", "Erick"),
    ("cassandra", "home_feed", "(user_id, limit=20)", "FR-32", "Erick"),
)


class BookConnectService:
    def __init__(self, mongo, cassandra, chroma, dgraph=None, llm=None, settings=None):
        self.settings = settings or get_settings()
        self.mongo = mongo
        self.cassandra = cassandra
        self.chroma = chroma
        self.dgraph = dgraph or build_dgraph_adapter(self.settings)
        self.llm = llm or AnthropicLLM()

    def _sync(self, results, name, fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
            results[name] = "ok"
        except Exception as exc:
            results[name] = f"error: {exc.__class__.__name__}: {exc}"

    def _hook(self, store, name):
        fn = getattr(getattr(self, store), name, None)
        return fn if callable(fn) else None

    def pending_integrations(self):
        """Optional hooks of other modules that are not implemented yet."""
        return [
            {"store": store, "function": name, "params": params, "requirements": reqs, "owner": owner}
            for store, name, params, reqs, owner in OPTIONAL_HOOKS
            if self._hook(store, name) is None
        ]

    def _log_event(self, sync, key, user, event_type, book_id=None, book_title=None, details=None):
        """Log an activity event in Cassandra and, when available, copy it to the
        home feed of every follower (fan-out on write; follower ids come from ~follows)."""
        self._sync(sync, key, self.cassandra.log_event, user["_id"], event_type, book_id, book_title, details)
        fan_out = self._hook("cassandra", "fan_out_event")
        if fan_out is None or not self.dgraph.enabled:
            return
        try:
            followers = self.dgraph.followers(user["_id"])
        except Exception as exc:
            sync[f"{key}_fanout"] = f"error: {exc.__class__.__name__}: {exc}"
            return
        if followers:
            self._sync(
                sync, f"{key}_fanout", fan_out, followers, user["_id"], user["username"], event_type,
                book_id, book_title, details,
            )

    def _user(self, user_id):
        user = self.mongo.get_user(user_id)
        if not user:
            raise NotFound(f"User not found: {user_id}")
        return user

    def _book(self, book_id):
        book = self.mongo.get_book(book_id)
        if not book:
            raise NotFound(f"Book not found: {book_id}")
        return book

    def create_user(self, username, email, display_name, bio="", favorite_genres=None, language="es", theme="light"):
        user = self.mongo.create_user(username, email, display_name, bio, favorite_genres, language, theme)
        sync = {}
        self._sync(sync, "dgraph", self.dgraph.upsert_user, user)
        return {"user": user, "sync": sync}

    def get_user(self, user_id):
        return self._user(user_id)

    def update_user(self, user_id, **fields):
        self._user(user_id)
        user = self.mongo.update_user(user_id, **fields)
        if user and fields.get("display_name") is not None:
            try:
                self.dgraph.upsert_user(user)
            except Exception as exc:
                log.warning("Dgraph user update failed for %s: %s", user_id, exc)
        return user

    def deactivate_user(self, user_id):
        """FR-05: flag the account in MongoDB and remove its follows edges in Dgraph."""
        self._user(user_id)
        deactivate = self._hook("mongo", "deactivate_user")
        if deactivate is None:
            return {"deactivated": False, "reason": "MongoRepo.deactivate_user is not implemented yet"}
        deactivate(user_id)
        sync = {}
        # Remember who is connected before the edges disappear, so that the follower/following
        # counters of those readers can be corrected afterwards (one -1 per removed edge).
        followers, following = [], []
        if self.dgraph.enabled:
            try:
                followers, following = self.dgraph.followers(user_id), self.dgraph.following(user_id)
            except Exception as exc:
                sync["dgraph_edges"] = f"error: {exc.__class__.__name__}: {exc}"
        self._sync(sync, "dgraph", self.dgraph.remove_follows, user_id)
        counters = self._hook("mongo", "increment_follow_counters")
        if counters and sync.get("dgraph") == "ok" and (followers or following):
            for follower_id in followers:
                self._sync(sync, f"mongodb_counters:{follower_id}", counters, follower_id, user_id, -1)
            for followee_id in following:
                self._sync(sync, f"mongodb_counters:{followee_id}", counters, user_id, followee_id, -1)
        return {"deactivated": True, "sync": sync}

    def delete_user(self, user_id):
        self._user(user_id)
        outcome = self.mongo.delete_user(user_id)
        sync = {}
        for review_id in outcome["review_ids"]:
            self._sync(sync, f"chroma:{review_id}", self.chroma.delete_passage, review_id)
        for book_id in outcome["book_ids"]:
            summary = self.mongo.recompute_rating_summary(book_id)
            self._sync(sync, f"chroma_rating:{book_id}", self.chroma.set_rating_metadata, book_id, summary["avg"], summary["count"])
        self._sync(sync, "dgraph", self.dgraph.delete_user, user_id)
        outcome["sync"] = sync
        return outcome

    def add_book(self, title, authors, genres, description, published_year, page_count, cover_url=None, tags=None):
        book = self.mongo.add_book(title, authors, genres, description, published_year, page_count, cover_url, tags)
        sync = {}
        self._sync(sync, "chroma", self._index_book, book)
        self._sync(sync, "dgraph", self.dgraph.upsert_book, book)
        return {"book": book, "sync": sync}

    def _index_book(self, book):
        self.chroma.upsert_book(book)
        self.chroma.upsert_passage(
            f"{book['_id']}#description",
            book["description"],
            {"kind": "description", "book_id": book["_id"], "title": book["title"]},
        )

    def update_book(self, book_id, **fields):
        self._book(book_id)
        book = self.mongo.update_book(book_id, **fields)
        sync = {}
        self._sync(sync, "chroma", self._index_book, book)
        self._sync(sync, "dgraph", self.dgraph.upsert_book, book)
        return {"book": book, "sync": sync}

    def delete_book(self, book_id):
        self._book(book_id)
        outcome = self.mongo.delete_book(book_id)
        sync = {}
        self._sync(sync, "chroma", self.chroma.delete_book_vectors, book_id)
        for user_id in outcome["affected_user_ids"]:
            self.mongo.refresh_user_stats(user_id)
        self._sync(sync, "dgraph", self.dgraph.delete_book, book_id)
        outcome["sync"] = sync
        return outcome

    def get_book(self, book_id):
        return self._book(book_id)

    def add_to_list(self, user_id, book_id, status):
        if status not in STATUSES:
            raise ValueError(f"Status must be one of {STATUSES}")
        user = self._user(user_id)
        book = self._book(book_id)
        entry, previous = self.mongo.upsert_list_entry(user_id, book, status)
        sync = {}
        if previous is None:
            self._log_event(sync, "cassandra", user, "BOOK_ADDED", book_id, book["title"], {"status": status})
            self._sync(sync, "cassandra_history", self.cassandra.log_status_change, user_id, book_id, None, status)
        elif previous != status:
            self._log_event(sync, "cassandra", user, "STATUS_CHANGED", book_id, book["title"], {"from": previous, "to": status})
            self._sync(sync, "cassandra_history", self.cassandra.log_status_change, user_id, book_id, previous, status)
        # FR-12..FR-15: one exclusive shelf edge per (user, book); the old one is swapped.
        # Written on every call (idempotent), so repeating the action repairs a failed sync.
        dates = entry or {}
        at = dates.get("finished_at") if status == "read" else dates.get("started_at") or dates.get("added_at")
        self._sync(sync, "dgraph", self.dgraph.set_shelf, user_id, book_id, status, at)
        stats = self.mongo.refresh_user_stats(user_id)
        return {"entry": entry, "previous_status": previous, "stats": stats, "sync": sync}

    def remove_from_list(self, user_id, book_id):
        user = self._user(user_id)
        book = self._book(book_id)
        removed = self.mongo.remove_entry(user_id, book_id)
        sync = {}
        if removed:
            self._log_event(sync, "cassandra", user, "BOOK_REMOVED", book_id, book["title"], {})
            self._sync(sync, "dgraph", self.dgraph.clear_shelf, user_id, book_id)
            self.mongo.refresh_user_stats(user_id)
        return {"removed": bool(removed), "sync": sync}

    def update_progress(self, user_id, book_id, pages):
        entry = self.mongo.update_progress(user_id, book_id, pages)
        if not entry:
            raise NotFound("Book is not on the user's shelf")
        return entry

    def get_list(self, user_id, status=None):
        self._user(user_id)
        return self.mongo.get_list(user_id, status)

    def rate_and_review(self, user_id, book_id, rating, text=""):
        rating = int(rating)
        if rating < 1 or rating > 5:
            raise ValueError("Rating must be between 1 and 5")
        user = self._user(user_id)
        book = self._book(book_id)
        text = (text or "").strip()
        review, created = self.mongo.upsert_review(user, book_id, rating, text)
        summary = self.mongo.recompute_rating_summary(book_id)
        sync = {}
        self._sync(sync, "chroma_rating", self.chroma.set_rating_metadata, book_id, summary["avg"], summary["count"])
        if text:
            self._sync(
                sync, "chroma_passage", self.chroma.upsert_passage, review["_id"], text,
                {"kind": "review", "book_id": book_id, "title": book["title"], "username": user["username"], "rating": rating},
            )
        else:
            self._sync(sync, "chroma_passage", self.chroma.delete_passage, review["_id"])
        # FR-19 / FR-21: likes edge with the rating as facet (every rating is kept;
        # graph recommendations only use ratings >= 4).
        self._sync(sync, "dgraph", self.dgraph.set_like, user_id, book_id, rating, review.get("updated_at"))
        self._log_event(sync, "cassandra_rating", user, "RATING_SUBMITTED", book_id, book["title"], {"rating": rating})
        if text:
            self._log_event(sync, "cassandra_review", user, "REVIEW_POSTED", book_id, book["title"], {"rating": rating})
        self.mongo.refresh_user_stats(user_id)
        return {"review": review, "created": created, "rating_summary": summary, "sync": sync}

    def delete_review(self, user_id, book_id):
        self._user(user_id)
        removed = self.mongo.delete_review(user_id, book_id)
        if not removed:
            raise NotFound("Review not found")
        summary = self.mongo.recompute_rating_summary(book_id)
        sync = {}
        self._sync(sync, "chroma_passage", self.chroma.delete_passage, removed["_id"])
        self._sync(sync, "chroma_rating", self.chroma.set_rating_metadata, book_id, summary["avg"], summary["count"])
        self._sync(sync, "dgraph", self.dgraph.set_like, user_id, book_id, 0)
        self.mongo.refresh_user_stats(user_id)
        return {"rating_summary": summary, "sync": sync}

    def reviews_for_book(self, book_id, limit=20, skip=0, min_rating=None):
        self._book(book_id)
        return self.mongo.reviews_for_book(book_id, limit, skip, min_rating)

    def follow(self, user_id, target_id):
        if user_id == target_id:
            raise ValueError("A user cannot follow themselves")
        user = self._user(user_id)
        target = self._user(target_id)
        if not self.dgraph.enabled:
            return {"followed": False, "reason": "Dgraph integration is disabled"}
        # Dgraph is the store of record for follows: if this write fails the follow fails.
        already = self.dgraph.is_following(user_id, target_id)
        self.dgraph.follow(user_id, target_id)
        sync = {"dgraph": "ok"}
        if not already:
            counters = self._hook("mongo", "increment_follow_counters")
            if counters:
                self._sync(sync, "mongodb_counters", counters, user_id, target_id, 1)
        # Same as before the Dgraph integration: one FOLLOWED event per call, and a
        # Cassandra error is raised to the caller.
        self.cassandra.log_event(user_id, "FOLLOWED", None, None, {"target": target_id, "target_username": target["username"]})
        sync["cassandra"] = "ok"
        return {"followed": True, "already_following": already, "sync": sync}

    def unfollow(self, user_id, target_id):
        self._user(user_id)
        if not self.dgraph.enabled:
            return {"unfollowed": False, "reason": "Dgraph integration is disabled"}
        was_following = self.dgraph.is_following(user_id, target_id)
        self.dgraph.unfollow(user_id, target_id)
        sync = {"dgraph": "ok"}
        if was_following:
            counters = self._hook("mongo", "increment_follow_counters")
            if counters:
                self._sync(sync, "mongodb_counters", counters, user_id, target_id, -1)
        return {"unfollowed": True, "was_following": was_following, "sync": sync}

    def timeline(self, user_id, limit=20):
        self._user(user_id)
        return self.cassandra.recent_activity(user_id, limit)

    def following_timeline(self, user_id, limit=20):
        """FR-32: events of the readers I follow. Uses the precomputed home feed
        when Cassandra provides it, otherwise merges the followees' timelines."""
        self._user(user_id)
        if not self.dgraph.enabled:
            return {"available": False, "events": []}
        home_feed = self._hook("cassandra", "home_feed")
        if home_feed:
            return {"available": True, "source": "home_feed", "events": home_feed(user_id, limit)}
        followees = self.dgraph.following(user_id)
        return {"available": True, "source": "merged", "events": self.cassandra.merged_timeline(followees, limit)}

    # ---------------------------------------------------------------- social graph (Dgraph)

    def social_summary(self, user_id, limit=20):
        """FR-27 (D3): followers and following with their counts."""
        self._user(user_id)
        return self.dgraph.social_summary(user_id, limit)

    def what_is_reading(self, user_id, target_id):
        """FR-28: Currently Reading list of a reader I follow (follows check in Dgraph,
        list from MongoDB)."""
        self._user(user_id)
        self._user(target_id)
        if not self.dgraph.enabled:
            return {"allowed": False, "reason": "Dgraph integration is disabled", "books": []}
        if user_id != target_id and not self.dgraph.is_following(user_id, target_id):
            return {"allowed": False, "reason": "You do not follow this reader", "books": []}
        return {"allowed": True, "books": self.mongo.get_list(target_id, "currently_reading")}

    def similar_readers(self, user_id, limit=5):
        """FR-29 (D1): readers ranked by the number of liked books (rating >= 4) we share."""
        self._user(user_id)
        return self.dgraph.similar_readers(user_id, limit)

    def graph_recommendations(self, user_id, n=5):
        """FR-30 (D2): books liked by similar readers, hydrated from MongoDB."""
        self._user(user_id)
        rows = self.dgraph.recommend_books(user_id, n)
        books = {b["_id"]: b for b in self.mongo.get_books([r["book_id"] for r in rows])}
        out = []
        for row in rows:
            book = books.get(row["book_id"])
            if not book:
                continue
            out.append(
                {
                    "book_id": book["_id"],
                    "title": book["title"],
                    "authors": book["authors"],
                    "genres": book["genres"],
                    "year": book["published_year"],
                    "rating_summary": book.get("rating_summary", {}),
                    "readers": row.get("readers", 0),
                }
            )
        return out

    def connection_path(self, user_id, target_id):
        """D3: shortest chain of follows between two readers."""
        self._user(user_id)
        self._user(target_id)
        return self.dgraph.connection_path(user_id, target_id)

    def search_books(self, query, n=5, genre=None, year_from=None, year_to=None):
        rows = self.chroma.search(query, n, genre, year_from, year_to, max_distance=self.settings.semantic_max_distance)
        return self._enrich(rows)

    def similar_books(self, book_id, n=5):
        self._book(book_id)
        return self._enrich(self.chroma.similar_to(book_id, n))

    def recommendations(self, user_id, n=5):
        self._user(user_id)
        liked = self.mongo.liked_book_ids(user_id)
        exclude = self.mongo.shelf_book_ids(user_id)
        return self._enrich(self.chroma.recommend_from(liked, exclude, n))

    def _enrich(self, rows):
        books = {b["_id"]: b for b in self.mongo.get_books([r["id"] for r in rows])}
        out = []
        for row in rows:
            book = books.get(row["id"])
            if not book:
                continue
            out.append(
                {
                    "book_id": book["_id"],
                    "title": book["title"],
                    "authors": book["authors"],
                    "genres": book["genres"],
                    "year": book["published_year"],
                    "rating_summary": book.get("rating_summary", {}),
                    "similarity": row["similarity"],
                    "distance": row["distance"],
                }
            )
        return out

    def ask(self, question):
        return answer_question(
            self.chroma, question, self.llm, self.settings.rag_top_k, self.settings.semantic_max_distance
        )

    def shelf_stats(self, user_id):
        self._user(user_id)
        return self.mongo.user_shelf_stats(user_id)


def build_service():
    from .. import connections
    from ..repositories.cassandra_repo import CassandraRepo
    from ..repositories.chroma_repo import ChromaRepo
    from ..repositories.mongo_repo import MongoRepo
    from .embeddings import Embedder

    settings = get_settings()
    mongo = MongoRepo(connections.mongo_db())
    cassandra = CassandraRepo(connections.cassandra_session(True), settings.activity_max_buckets)
    chroma = ChromaRepo(
        connections.chroma_client(),
        Embedder(settings.embedding_model),
        settings.chroma_books_collection,
        settings.chroma_passages_collection,
    )
    return BookConnectService(mongo, cassandra, chroma, settings=settings)
