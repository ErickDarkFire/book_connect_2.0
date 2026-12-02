"""Interface between the application and the graph database.

The service layer only talks to this interface. When DGRAPH_ENABLED=false the
NullDgraphAdapter is used and every graph feature degrades gracefully; with
DGRAPH_ENABLED=true the PyDgraphAdapter (services/dgraph_impl.py) is used.
"""

# Shelf status (MongoDB reading_lists.status) -> exclusive shelf edge in Dgraph.
SHELF_EDGES = {
    "want_to_read": "wants_to_read",
    "currently_reading": "currently_reading",
    "read": "has_read",
}

# A likes edge stores every rating (facet rating 1-5); recommendations and
# similar readers only use ratings at or above this value.
LIKE_THRESHOLD = 4


class DgraphAdapter:
    enabled = True

    # nodes
    def upsert_user(self, user):
        raise NotImplementedError

    def upsert_book(self, book):
        raise NotImplementedError

    def delete_user(self, user_id):
        raise NotImplementedError

    def delete_book(self, book_id):
        raise NotImplementedError

    # edges
    def follow(self, user_id, target_id):
        raise NotImplementedError

    def unfollow(self, user_id, target_id):
        raise NotImplementedError

    def remove_follows(self, user_id):
        raise NotImplementedError

    def set_like(self, user_id, book_id, rating, at=None):
        raise NotImplementedError

    def set_shelf(self, user_id, book_id, status, at=None):
        raise NotImplementedError

    def clear_shelf(self, user_id, book_id):
        raise NotImplementedError

    def mark_read(self, user_id, book_id, at=None):
        raise NotImplementedError

    def unmark_read(self, user_id, book_id):
        raise NotImplementedError

    # reads
    def following(self, user_id):
        raise NotImplementedError

    def followers(self, user_id):
        raise NotImplementedError

    def is_following(self, user_id, target_id):
        raise NotImplementedError

    def social_summary(self, user_id, limit=20):
        raise NotImplementedError

    def similar_readers(self, user_id, limit=5):
        raise NotImplementedError

    def recommend_books(self, user_id, limit=5):
        raise NotImplementedError

    def connection_path(self, user_id, target_id, max_hops=6):
        raise NotImplementedError

    def counts(self):
        raise NotImplementedError


class NullDgraphAdapter(DgraphAdapter):
    enabled = False

    def upsert_user(self, user):
        return None

    def upsert_book(self, book):
        return None

    def delete_user(self, user_id):
        return None

    def delete_book(self, book_id):
        return None

    def follow(self, user_id, target_id):
        return None

    def unfollow(self, user_id, target_id):
        return None

    def remove_follows(self, user_id):
        return None

    def set_like(self, user_id, book_id, rating, at=None):
        return None

    def set_shelf(self, user_id, book_id, status, at=None):
        return None

    def clear_shelf(self, user_id, book_id):
        return None

    def mark_read(self, user_id, book_id, at=None):
        return None

    def unmark_read(self, user_id, book_id):
        return None

    def following(self, user_id):
        return []

    def followers(self, user_id):
        return []

    def is_following(self, user_id, target_id):
        return False

    def social_summary(self, user_id, limit=20):
        return {"following_count": 0, "followers_count": 0, "following": [], "followers": []}

    def similar_readers(self, user_id, limit=5):
        return []

    def recommend_books(self, user_id, limit=5):
        return []

    def connection_path(self, user_id, target_id, max_hops=6):
        return []

    def counts(self):
        return {}


def build_dgraph_adapter(settings):
    if not settings.dgraph_enabled:
        return NullDgraphAdapter()
    from ..connections import dgraph_client
    from .dgraph_impl import PyDgraphAdapter

    return PyDgraphAdapter(client=dgraph_client())
