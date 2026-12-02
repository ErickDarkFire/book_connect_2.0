from ..config import get_settings
from ..repositories.mongo_repo import STATUSES
from .dgraph_adapter import build_dgraph_adapter
from .llm import AnthropicLLM
from .rag import answer_question


class NotFound(LookupError):
    pass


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
        return self.mongo.update_user(user_id, **fields)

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
        self._user(user_id)
        book = self._book(book_id)
        entry, previous = self.mongo.upsert_list_entry(user_id, book, status)
        sync = {}
        if previous is None:
            self._sync(sync, "cassandra", self.cassandra.log_event, user_id, "BOOK_ADDED", book_id, book["title"], {"status": status})
            self._sync(sync, "cassandra_history", self.cassandra.log_status_change, user_id, book_id, None, status)
        elif previous != status:
            self._sync(
                sync, "cassandra", self.cassandra.log_event, user_id, "STATUS_CHANGED", book_id, book["title"],
                {"from": previous, "to": status},
            )
            self._sync(sync, "cassandra_history", self.cassandra.log_status_change, user_id, book_id, previous, status)
        if status == "read" and previous != "read":
            self._sync(sync, "dgraph", self.dgraph.mark_read, user_id, book_id)
        elif previous == "read" and status != "read":
            self._sync(sync, "dgraph", self.dgraph.unmark_read, user_id, book_id)
        stats = self.mongo.refresh_user_stats(user_id)
        return {"entry": entry, "previous_status": previous, "stats": stats, "sync": sync}

    def remove_from_list(self, user_id, book_id):
        self._user(user_id)
        book = self._book(book_id)
        removed = self.mongo.remove_entry(user_id, book_id)
        sync = {}
        if removed:
            self._sync(sync, "cassandra", self.cassandra.log_event, user_id, "BOOK_REMOVED", book_id, book["title"], {})
            self._sync(sync, "dgraph", self.dgraph.unmark_read, user_id, book_id)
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
        self._sync(sync, "dgraph", self.dgraph.set_like, user_id, book_id, rating)
        self._sync(sync, "cassandra_rating", self.cassandra.log_event, user_id, "RATING_SUBMITTED", book_id, book["title"], {"rating": rating})
        if text:
            self._sync(sync, "cassandra_review", self.cassandra.log_event, user_id, "REVIEW_POSTED", book_id, book["title"], {"rating": rating})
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
        self._user(user_id)
        target = self._user(target_id)
        if not self.dgraph.enabled:
            return {"followed": False, "reason": "Dgraph integration is disabled"}
        self.dgraph.follow(user_id, target_id)
        self.cassandra.log_event(user_id, "FOLLOWED", None, None, {"target": target_id, "target_username": target["username"]})
        return {"followed": True}

    def unfollow(self, user_id, target_id):
        self._user(user_id)
        if not self.dgraph.enabled:
            return {"unfollowed": False, "reason": "Dgraph integration is disabled"}
        self.dgraph.unfollow(user_id, target_id)
        return {"unfollowed": True}

    def timeline(self, user_id, limit=20):
        self._user(user_id)
        return self.cassandra.recent_activity(user_id, limit)

    def following_timeline(self, user_id, limit=20):
        self._user(user_id)
        if not self.dgraph.enabled:
            return {"available": False, "events": []}
        followees = self.dgraph.following(user_id)
        return {"available": True, "events": self.cassandra.merged_timeline(followees, limit)}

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
