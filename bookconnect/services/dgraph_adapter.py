class DgraphAdapter:
    enabled = True

    def upsert_user(self, user):
        raise NotImplementedError

    def upsert_book(self, book):
        raise NotImplementedError

    def follow(self, user_id, target_id):
        raise NotImplementedError

    def unfollow(self, user_id, target_id):
        raise NotImplementedError

    def following(self, user_id):
        raise NotImplementedError

    def set_like(self, user_id, book_id, rating):
        raise NotImplementedError

    def mark_read(self, user_id, book_id):
        raise NotImplementedError

    def unmark_read(self, user_id, book_id):
        raise NotImplementedError

    def similar_readers(self, user_id, limit=5):
        raise NotImplementedError

    def recommend_books(self, user_id, limit=5):
        raise NotImplementedError

    def delete_user(self, user_id):
        raise NotImplementedError

    def delete_book(self, book_id):
        raise NotImplementedError


class NullDgraphAdapter(DgraphAdapter):
    enabled = False

    def upsert_user(self, user):
        return None

    def upsert_book(self, book):
        return None

    def follow(self, user_id, target_id):
        return None

    def unfollow(self, user_id, target_id):
        return None

    def following(self, user_id):
        return []

    def set_like(self, user_id, book_id, rating):
        return None

    def mark_read(self, user_id, book_id):
        return None

    def unmark_read(self, user_id, book_id):
        return None

    def similar_readers(self, user_id, limit=5):
        return []

    def recommend_books(self, user_id, limit=5):
        return []

    def delete_user(self, user_id):
        return None

    def delete_book(self, book_id):
        return None


def build_dgraph_adapter(settings):
    if not settings.dgraph_enabled:
        return NullDgraphAdapter()
    from .dgraph_impl import PyDgraphAdapter

    return PyDgraphAdapter(settings.dgraph_host, settings.dgraph_grpc_port)
