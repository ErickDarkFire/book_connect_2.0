"""Capa de integración - responsable: Alejandro.

Coordina las 4 bases (ver avance, sección 1.2). Siempre escribe primero en MongoDB;
las demás escrituras son upserts por id, así que se pueden reintentar sin duplicar.
app.py solo debe llamar funciones de este archivo.
"""
from db import mongo, chroma, dgraph_db, cassandra_db


def register_user(username: str, email: str, display_name: str) -> str:
    user_id = mongo.create_user(username, email, display_name)
    dgraph_db.upsert_user(user_id, username, display_name)
    return user_id


def add_book(book: dict) -> str:
    book_id = mongo.create_book(book)
    dgraph_db.upsert_book(book_id, book["title"], [a["name"] for a in book["authors"]],
                          book["published_year"], book["genres"])
    chroma.upsert_book({**book, "_id": book_id})
    return book_id


def edit_book(book_id: str, **fields) -> None:
    if mongo.update_book(book_id, **fields):
        chroma.upsert_book(mongo.get_book(book_id))


def set_list_status(user_id: str, book_id: str, status: str) -> None:
    """FR-12..15."""
    old = mongo.upsert_list_entry(user_id, book_id, status)
    dgraph_db.set_shelf(user_id, book_id, status)
    cassandra_db.log_status_change(user_id, book_id, old, status)
    _event(user_id, "BOOK_ADDED_TO_LIST" if old is None else "STATUS_CHANGED",
           book_id, {"old": old or "", "new": status})


def remove_from_shelf(user_id: str, book_id: str) -> None:
    """FR-18."""
    mongo.remove_list_entry(user_id, book_id)
    dgraph_db.set_shelf(user_id, book_id, None)


def rate_book(user_id: str, book_id: str, rating: int, text: str | None = None) -> None:
    """FR-19/20/21."""
    mongo.upsert_review(user_id, book_id, rating, text)
    dgraph_db.set_like(user_id, book_id, rating)
    # TODO: si es edición (FR-21), ajustar con la diferencia contra el rating anterior
    cassandra_db.inc_book_counters(book_id, ratings_count=1, ratings_sum=rating)
    _event(user_id, "RATING_SUBMITTED", book_id, {"rating": str(rating)})
    if text:
        _event(user_id, "REVIEW_POSTED", book_id, {"rating": str(rating)})


def follow_user(follower_id: str, followee_id: str) -> None:
    """FR-25."""
    dgraph_db.follow(follower_id, followee_id)
    mongo.inc_follow_counters(follower_id, followee_id, +1)
    _event(follower_id, "USER_FOLLOWED", None, {"followee_id": followee_id})


def unfollow_user(follower_id: str, followee_id: str) -> None:
    """FR-26."""
    dgraph_db.unfollow(follower_id, followee_id)
    mongo.inc_follow_counters(follower_id, followee_id, -1)


def deactivate_user(user_id: str) -> None:
    """FR-05."""
    mongo.deactivate_user(user_id)
    dgraph_db.remove_all_follows(user_id)


def what_is_reading(viewer_id: str, other_id: str) -> list[dict]:
    """FR-28."""
    if not dgraph_db.is_following(viewer_id, other_id):
        return []
    return mongo.get_list(other_id, "current")


def semantic_search(text: str) -> list[dict]:
    """FR-34."""
    return mongo.get_books(chroma.semantic_search(text))


def personalised_recs(user_id: str) -> list[dict]:
    """FR-36."""
    liked = dgraph_db.liked_book_ids(user_id)
    shelf = [e["book_id"] for s in ("want", "current", "read") for e in mongo.get_list(user_id, s)]
    return mongo.get_books(chroma.recommend_from_taste(liked, shelf))


def _event(user_id: str, event_type: str, book_id: str | None, payload: dict) -> None:
    """Registra el evento en Cassandra con fan-out a los seguidores (FR-31..33)."""
    user = mongo.get_user(user_id)
    book = mongo.get_book(book_id) if book_id else None
    cassandra_db.log_event(user_id, user["username"], event_type, book_id,
                           book["title"] if book else None, payload,
                           dgraph_db.get_follower_ids(user_id))
