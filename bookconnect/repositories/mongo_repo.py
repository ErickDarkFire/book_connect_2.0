from datetime import datetime, timezone
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError, WriteError

STATUSES = ("want_to_read", "currently_reading", "read")


class DuplicateError(ValueError):
    pass


class ValidationFailed(ValueError):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def new_id(prefix):
    return f"{prefix}_{uuid4().hex[:8]}"


def _insert(collection, doc):
    try:
        collection.insert_one(doc)
    except DuplicateKeyError as exc:
        raise DuplicateError(f"Duplicate value in {collection.name}: {exc.details.get('keyValue', '')}") from exc
    except WriteError as exc:
        if exc.code == 121:
            raise ValidationFailed(f"Document rejected by schema validation in {collection.name}") from exc
        raise
    return doc


def _summarize_stage_names(plan, found=None):
    found = found if found is not None else []
    if isinstance(plan, dict):
        if "stage" in plan:
            found.append(plan["stage"])
        for key in ("inputStage", "queryPlan"):
            if key in plan:
                _summarize_stage_names(plan[key], found)
        for stage in plan.get("inputStages", []):
            _summarize_stage_names(stage, found)
    return found


def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for value in obj.values():
            hit = _find_key(value, key)
            if hit is not None:
                return hit
    elif isinstance(obj, list):
        for value in obj:
            hit = _find_key(value, key)
            if hit is not None:
                return hit
    return None


def summarize_explain(explain):
    winning = _find_key(explain, "winningPlan")
    stats = _find_key(explain, "executionStats") or {}
    return {
        "stages": _summarize_stage_names(winning) if winning else [],
        "keys_examined": stats.get("totalKeysExamined"),
        "docs_examined": stats.get("totalDocsExamined"),
        "returned": stats.get("nReturned"),
        "millis": stats.get("executionTimeMillis"),
    }


class MongoRepo:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.books = db.books
        self.reading_lists = db.reading_lists
        self.reviews = db.reviews

    def create_user(self, username, email, display_name, bio="", favorite_genres=None, language="es", theme="light", user_id=None):
        doc = {
            "_id": user_id or new_id("usr"),
            "username": username.strip().lower(),
            "email": email.strip().lower(),
            "display_name": display_name.strip(),
            "bio": bio,
            "favorite_genres": list(dict.fromkeys(favorite_genres or [])),
            "preferences": {"language": language, "theme": theme},
            "stats": {"books_read": 0, "reviews_count": 0, "followers_count": 0, "following_count": 0},
            "created_at": utcnow(),
        }
        return _insert(self.users, doc)

    def get_user(self, user_id):
        return self.users.find_one({"_id": user_id})

    def get_user_by_username(self, username):
        return self.users.find_one({"username": username.strip().lower()})

    def list_users(self, limit=50, include_inactive=False):
        # A missing "active" field means the account is active (users created before FR-05).
        filt = {} if include_inactive else {"active": {"$ne": False}}
        return list(self.users.find(filt).sort("username", ASCENDING).limit(limit))

    def update_user(self, user_id, display_name=None, bio=None, favorite_genres=None, language=None, theme=None):
        changes = {}
        if display_name is not None:
            changes["display_name"] = display_name
        if bio is not None:
            changes["bio"] = bio
        if favorite_genres is not None:
            changes["favorite_genres"] = list(dict.fromkeys(favorite_genres))
        if language is not None:
            changes["preferences.language"] = language
        if theme is not None:
            changes["preferences.theme"] = theme
        if not changes:
            return self.get_user(user_id)
        try:
            user = self.users.find_one_and_update({"_id": user_id}, {"$set": changes}, return_document=ReturnDocument.AFTER)
        except WriteError as exc:
            if exc.code == 121:
                raise ValidationFailed("User update rejected by schema validation") from exc
            raise
        if user and display_name is not None:
            self.reviews.update_many({"user_id": user_id}, {"$set": {"user.display_name": display_name}})
        return user

    def delete_user(self, user_id):
        review_docs = list(self.reviews.find({"user_id": user_id}, {"book_id": 1}))
        lists_deleted = self.reading_lists.delete_many({"user_id": user_id}).deleted_count
        reviews_deleted = self.reviews.delete_many({"user_id": user_id}).deleted_count
        user_deleted = self.users.delete_one({"_id": user_id}).deleted_count
        return {
            "user_deleted": user_deleted,
            "lists_deleted": lists_deleted,
            "reviews_deleted": reviews_deleted,
            "review_ids": [r["_id"] for r in review_docs],
            "book_ids": sorted({r["book_id"] for r in review_docs}),
        }

    def refresh_user_stats(self, user_id):
        stats = {
            "books_read": self.reading_lists.count_documents({"user_id": user_id, "status": "read"}),
            "reviews_count": self.reviews.count_documents({"user_id": user_id}),
        }
        # Set only these two fields: replacing the whole "stats" object would erase the
        # follower/following counters kept by increment_follow_counters().
        self.users.update_one(
            {"_id": user_id},
            {"$set": {"stats.books_read": stats["books_read"], "stats.reviews_count": stats["reviews_count"]}},
        )
        return stats

    def increment_follow_counters(self, follower_id, followee_id, delta):
        """Integration hook (FR-41; Intermediate Revision FR-25/FR-26).

        Dgraph owns the follows edges; MongoDB only keeps cheap counters on the profile:
        stats.following_count on the follower and stats.followers_count on the followee.
        Each update is one atomic pipeline update that treats a missing counter as 0 and
        never goes below 0, so a repeated unfollow cannot produce negative counters.
        """
        delta = int(delta)
        if delta == 0 or follower_id == followee_id:
            return {"follower_updated": False, "followee_updated": False}

        def bump(field):
            path = f"stats.{field}"
            return [{"$set": {path: {"$max": [0, {"$add": [{"$ifNull": [f"${path}", 0]}, delta]}]}}}]

        try:
            follower = self.users.update_one({"_id": follower_id}, bump("following_count"))
            followee = self.users.update_one({"_id": followee_id}, bump("followers_count"))
        except WriteError as exc:
            if exc.code == 121:
                raise ValidationFailed("Follow counter update rejected by schema validation") from exc
            raise
        return {"follower_updated": follower.matched_count == 1, "followee_updated": followee.matched_count == 1}

    def deactivate_user(self, user_id):
        """Integration hook (FR-41; Intermediate Revision FR-05).

        Flags the account as inactive and returns the updated profile (None if the user
        does not exist). The follows edges are removed in Dgraph by the service layer.
        Calling it again keeps the original deactivated_at.
        """
        try:
            return self.users.find_one_and_update(
                {"_id": user_id},
                [{"$set": {"active": False, "deactivated_at": {"$ifNull": ["$deactivated_at", "$$NOW"]}}}],
                return_document=ReturnDocument.AFTER,
            )
        except WriteError as exc:
            if exc.code == 121:
                raise ValidationFailed("User deactivation rejected by schema validation") from exc
            raise

    def add_book(self, title, authors, genres, description, published_year, page_count, cover_url=None, tags=None, book_id=None):
        doc = {
            "_id": book_id or new_id("bk"),
            "title": title.strip(),
            "authors": list(authors),
            "genres": list(dict.fromkeys(genres)),
            "description": description.strip(),
            "published_year": int(published_year),
            "page_count": int(page_count),
            "tags": list(tags or []),
            "rating_summary": {"avg": 0.0, "count": 0},
        }
        if cover_url:
            doc["cover_url"] = cover_url
        return _insert(self.books, doc)

    def get_book(self, book_id):
        return self.books.find_one({"_id": book_id})

    def get_books(self, book_ids):
        found = {b["_id"]: b for b in self.books.find({"_id": {"$in": list(book_ids)}})}
        return [found[i] for i in book_ids if i in found]

    def update_book(self, book_id, title=None, authors=None, genres=None, description=None, published_year=None, page_count=None, tags=None):
        changes = {}
        if title is not None:
            changes["title"] = title
        if authors is not None:
            changes["authors"] = list(authors)
        if genres is not None:
            changes["genres"] = list(dict.fromkeys(genres))
        if description is not None:
            changes["description"] = description
        if published_year is not None:
            changes["published_year"] = int(published_year)
        if page_count is not None:
            changes["page_count"] = int(page_count)
        if tags is not None:
            changes["tags"] = list(tags)
        if not changes:
            return self.get_book(book_id)
        try:
            book = self.books.find_one_and_update({"_id": book_id}, {"$set": changes}, return_document=ReturnDocument.AFTER)
        except WriteError as exc:
            if exc.code == 121:
                raise ValidationFailed("Book update rejected by schema validation") from exc
            raise
        if book and ("title" in changes or "authors" in changes):
            propagate = {}
            if "title" in changes:
                propagate["book.title"] = changes["title"]
            if "authors" in changes:
                propagate["book.authors"] = changes["authors"]
            self.reading_lists.update_many({"book_id": book_id}, {"$set": propagate})
        return book

    def delete_book(self, book_id):
        user_ids = self.reading_lists.distinct("user_id", {"book_id": book_id})
        review_user_ids = self.reviews.distinct("user_id", {"book_id": book_id})
        review_ids = [r["_id"] for r in self.reviews.find({"book_id": book_id}, {"_id": 1})]
        lists_deleted = self.reading_lists.delete_many({"book_id": book_id}).deleted_count
        reviews_deleted = self.reviews.delete_many({"book_id": book_id}).deleted_count
        book_deleted = self.books.delete_one({"_id": book_id}).deleted_count
        return {
            "book_deleted": book_deleted,
            "lists_deleted": lists_deleted,
            "reviews_deleted": reviews_deleted,
            "review_ids": review_ids,
            "affected_user_ids": sorted(set(user_ids) | set(review_user_ids)),
        }

    def search_text(self, query, limit=10):
        cursor = (
            self.books.find({"$text": {"$search": query}}, {"score": {"$meta": "textScore"}})
            .sort([("score", {"$meta": "textScore"})])
            .limit(limit)
        )
        return list(cursor)

    def list_books(self, genre=None, limit=20, skip=0):
        filt = {"genres": genre} if genre else {}
        cursor = self.books.find(filt).sort([("rating_summary.avg", DESCENDING), ("title", ASCENDING)]).skip(skip).limit(limit)
        return list(cursor)

    def upsert_list_entry(self, user_id, book, status, progress_pages=None):
        if status not in STATUSES:
            raise ValidationFailed(f"Invalid status: {status}")
        ts = utcnow()
        entry_id = f"{user_id}|{book['_id']}"
        sets = {"status": status, "updated_at": ts}
        unsets = {}
        if status == "currently_reading":
            sets["started_at"] = ts
            unsets["finished_at"] = ""
            sets["progress_pages"] = int(progress_pages or 0)
        elif status == "read":
            sets["finished_at"] = ts
            sets["progress_pages"] = int(book["page_count"])
        else:
            unsets["started_at"] = ""
            unsets["finished_at"] = ""
            sets["progress_pages"] = 0
        base_book = {"title": book["title"], "authors": book["authors"]}
        if book.get("cover_url"):
            base_book["cover_url"] = book["cover_url"]
        update = {
            "$set": sets,
            "$setOnInsert": {"user_id": user_id, "book_id": book["_id"], "added_at": ts, "book": base_book},
        }
        if unsets:
            update["$unset"] = unsets
        before = self.reading_lists.find_one_and_update(
            {"_id": entry_id}, update, upsert=True, return_document=ReturnDocument.BEFORE
        )
        entry = self.reading_lists.find_one({"_id": entry_id})
        return entry, (before["status"] if before else None)

    def get_list(self, user_id, status=None, limit=100):
        filt = {"user_id": user_id}
        if status:
            filt["status"] = status
        return list(self.reading_lists.find(filt).sort("updated_at", DESCENDING).limit(limit))

    def get_list_entry(self, user_id, book_id):
        return self.reading_lists.find_one({"_id": f"{user_id}|{book_id}"})

    def remove_entry(self, user_id, book_id):
        return self.reading_lists.delete_one({"_id": f"{user_id}|{book_id}"}).deleted_count

    def update_progress(self, user_id, book_id, pages):
        entry = self.get_list_entry(user_id, book_id)
        book = self.get_book(book_id)
        if not entry or not book:
            return None
        pages = max(0, min(int(pages), int(book["page_count"])))
        return self.reading_lists.find_one_and_update(
            {"_id": entry["_id"]},
            {"$set": {"progress_pages": pages, "updated_at": utcnow()}},
            return_document=ReturnDocument.AFTER,
        )

    def upsert_review(self, user, book_id, rating, text=""):
        ts = utcnow()
        filt = {"user_id": user["_id"], "book_id": book_id}
        if self.reviews.find_one(filt, {"_id": 1}):
            doc = self.reviews.find_one_and_update(
                filt, {"$set": {"rating": int(rating), "text": text, "updated_at": ts}}, return_document=ReturnDocument.AFTER
            )
            return doc, False
        doc = {
            "_id": new_id("rev"),
            "user_id": user["_id"],
            "book_id": book_id,
            "rating": int(rating),
            "text": text,
            "user": {"username": user["username"], "display_name": user["display_name"]},
            "created_at": ts,
            "updated_at": ts,
        }
        _insert(self.reviews, doc)
        return doc, True

    def get_review(self, user_id, book_id):
        return self.reviews.find_one({"user_id": user_id, "book_id": book_id})

    def reviews_for_book(self, book_id, limit=20, skip=0, min_rating=None):
        filt = {"book_id": book_id}
        if min_rating:
            filt["rating"] = {"$gte": int(min_rating)}
        return list(self.reviews.find(filt).sort("created_at", DESCENDING).skip(skip).limit(limit))

    def reviews_by_user(self, user_id, limit=50):
        return list(self.reviews.find({"user_id": user_id}).sort("created_at", DESCENDING).limit(limit))

    def delete_review(self, user_id, book_id):
        return self.reviews.find_one_and_delete({"user_id": user_id, "book_id": book_id})

    def recompute_rating_summary(self, book_id):
        pipeline = [
            {"$match": {"book_id": book_id}},
            {"$group": {"_id": "$book_id", "avg": {"$avg": "$rating"}, "count": {"$sum": 1}}},
        ]
        result = list(self.reviews.aggregate(pipeline))
        if result:
            summary = {"avg": round(float(result[0]["avg"]), 2), "count": int(result[0]["count"])}
        else:
            summary = {"avg": 0.0, "count": 0}
        self.books.update_one({"_id": book_id}, {"$set": {"rating_summary": summary}})
        return summary

    def rating_distribution_pipeline(self, book_id):
        return [
            {"$match": {"book_id": book_id}},
            {"$group": {"_id": "$rating", "count": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        ]

    def rating_distribution(self, book_id):
        counts = {star: 0 for star in range(1, 6)}
        for row in self.reviews.aggregate(self.rating_distribution_pipeline(book_id)):
            counts[int(row["_id"])] = row["count"]
        return counts

    def top_rated_pipeline(self, genre=None, min_reviews=1, limit=10):
        pipeline = []
        if genre:
            pipeline.append({"$match": {"genres": genre}})
        pipeline += [
            {"$lookup": {"from": "reviews", "localField": "_id", "foreignField": "book_id", "as": "r"}},
            {"$match": {"r.0": {"$exists": True}}},
            {"$addFields": {"avg": {"$round": [{"$avg": "$r.rating"}, 2]}, "count": {"$size": "$r"}}},
            {"$match": {"count": {"$gte": int(min_reviews)}}},
            {"$project": {"title": 1, "authors": 1, "genres": 1, "avg": 1, "count": 1}},
            {"$sort": {"avg": -1, "count": -1, "title": 1}},
            {"$limit": int(limit)},
        ]
        return pipeline

    def top_rated_books(self, genre=None, min_reviews=1, limit=10):
        return list(self.books.aggregate(self.top_rated_pipeline(genre, min_reviews, limit)))

    def genre_popularity_pipeline(self, limit=10):
        return [
            {"$lookup": {"from": "books", "localField": "book_id", "foreignField": "_id", "as": "b"}},
            {"$unwind": "$b"},
            {"$unwind": "$b.genres"},
            {
                "$group": {
                    "_id": "$b.genres",
                    "entries": {"$sum": 1},
                    "readers": {"$addToSet": "$user_id"},
                    "finished": {"$sum": {"$cond": [{"$eq": ["$status", "read"]}, 1, 0]}},
                }
            },
            {"$project": {"_id": 0, "genre": "$_id", "entries": 1, "finished": 1, "readers": {"$size": "$readers"}}},
            {"$sort": {"entries": -1, "genre": 1}},
            {"$limit": int(limit)},
        ]

    def genre_popularity(self, limit=10):
        return list(self.reading_lists.aggregate(self.genre_popularity_pipeline(limit)))

    def user_shelf_pipeline(self, user_id):
        join = [
            {"$lookup": {"from": "books", "localField": "book_id", "foreignField": "_id", "as": "b"}},
            {"$unwind": "$b"},
        ]
        return [
            {"$match": {"user_id": user_id}},
            {
                "$facet": {
                    "by_status": [{"$group": {"_id": "$status", "count": {"$sum": 1}}}],
                    "by_genre": join
                    + [
                        {"$unwind": "$b.genres"},
                        {"$group": {"_id": "$b.genres", "count": {"$sum": 1}}},
                        {"$sort": {"count": -1, "_id": 1}},
                        {"$limit": 5},
                    ],
                    "pages_read": [{"$match": {"status": "read"}}]
                    + join
                    + [{"$group": {"_id": None, "pages": {"$sum": "$b.page_count"}, "books": {"$sum": 1}}}],
                }
            },
        ]

    def user_shelf_stats(self, user_id):
        rows = list(self.reading_lists.aggregate(self.user_shelf_pipeline(user_id)))
        facets = rows[0] if rows else {"by_status": [], "by_genre": [], "pages_read": []}
        by_status = {s: 0 for s in STATUSES}
        for row in facets["by_status"]:
            by_status[row["_id"]] = row["count"]
        pages = facets["pages_read"][0]["pages"] if facets["pages_read"] else 0
        return {
            "by_status": by_status,
            "top_genres": [{"genre": r["_id"], "count": r["count"]} for r in facets["by_genre"]],
            "pages_read": pages,
        }

    def also_read_pipeline(self, book_id, limit=5):
        return [
            {"$match": {"book_id": book_id, "status": "read"}},
            {
                "$lookup": {
                    "from": "reading_lists",
                    "let": {"uid": "$user_id"},
                    "pipeline": [
                        {
                            "$match": {
                                "$expr": {
                                    "$and": [
                                        {"$eq": ["$user_id", "$$uid"]},
                                        {"$eq": ["$status", "read"]},
                                        {"$ne": ["$book_id", book_id]},
                                    ]
                                }
                            }
                        }
                    ],
                    "as": "other",
                }
            },
            {"$unwind": "$other"},
            {"$group": {"_id": "$other.book_id", "title": {"$first": "$other.book.title"}, "readers": {"$sum": 1}}},
            {"$sort": {"readers": -1, "title": 1}},
            {"$limit": int(limit)},
        ]

    def also_read(self, book_id, limit=5):
        return [
            {"book_id": r["_id"], "title": r["title"], "readers": r["readers"]}
            for r in self.reading_lists.aggregate(self.also_read_pipeline(book_id, limit))
        ]

    def liked_book_ids(self, user_id, min_rating=4):
        return [r["book_id"] for r in self.reviews.find({"user_id": user_id, "rating": {"$gte": min_rating}}, {"book_id": 1})]

    def shelf_book_ids(self, user_id):
        return [e["book_id"] for e in self.reading_lists.find({"user_id": user_id}, {"book_id": 1})]

    def explain(self, command):
        raw = self.db.command({"explain": command, "verbosity": "executionStats"})
        return summarize_explain(raw)
