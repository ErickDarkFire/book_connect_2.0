"""MongoDB - responsable: Valentina.

Fuente de verdad de users y books. Genera user_id y book_id.
Colecciones: users, books, reading_list_entries, reviews (ver avance, sección 3).
"""
from pymongo import MongoClient

client = MongoClient("mongodb://localhost:27017")
db = client["bookconnect"]


def create_indexes():
    """Crea los índices de la sección 3.3."""
    raise NotImplementedError


# ---------- usuarios ----------
def create_user(username: str, email: str, display_name: str) -> str:
    """FR-01/02. Inserta en users y regresa el user_id."""
    raise NotImplementedError


def get_user(user_id: str) -> dict:
    raise NotImplementedError


def update_profile(user_id: str, **fields) -> None:
    """FR-03/04. $set de bio, avatar_url, preferences."""
    raise NotImplementedError


def deactivate_user(user_id: str) -> None:
    """FR-05. status = 'inactive'."""
    raise NotImplementedError


def inc_follow_counters(follower_id: str, followee_id: str, delta: int) -> None:
    """FR-25/26. stats.following del que sigue y stats.followers del seguido (+1 o -1)."""
    raise NotImplementedError


# ---------- libros ----------
def create_book(book: dict) -> str:
    """FR-06. Inserta en books y regresa el book_id."""
    raise NotImplementedError


def get_book(book_id: str) -> dict:
    """FR-07."""
    raise NotImplementedError


def get_books(book_ids: list[str]) -> list[dict]:
    """Para hidratar resultados de Chroma/Dgraph."""
    raise NotImplementedError


def update_book(book_id: str, **fields) -> bool:
    """FR-10. Regresa True si cambió algo que requiere re-embedding."""
    raise NotImplementedError


def books_by_genre(genre: str, limit: int = 10) -> list[dict]:
    """FR-08 / pipeline P1."""
    raise NotImplementedError


def search_books_text(text: str) -> list[dict]:
    """FR-09."""
    raise NotImplementedError


def filter_books(language: str, year_from: int, year_to: int) -> list[dict]:
    """FR-11."""
    raise NotImplementedError


# ---------- listas de lectura ----------
def upsert_list_entry(user_id: str, book_id: str, status: str) -> str | None:
    """FR-12..15. status: want | current | read. Regresa el status anterior (o None)."""
    raise NotImplementedError


def get_list(user_id: str, status: str) -> list[dict]:
    """FR-16."""
    raise NotImplementedError


def update_progress(user_id: str, book_id: str, current_page: int) -> None:
    """FR-17."""
    raise NotImplementedError


def remove_list_entry(user_id: str, book_id: str) -> None:
    """FR-18."""
    raise NotImplementedError


# ---------- reseñas ----------
def upsert_review(user_id: str, book_id: str, rating: int, text: str | None = None) -> None:
    """FR-19/20/21. Actualiza rating_stats con $inc."""
    raise NotImplementedError


def delete_review(user_id: str, book_id: str) -> None:
    """FR-21."""
    raise NotImplementedError


def reviews_of_book(book_id: str) -> list[dict]:
    """FR-22."""
    raise NotImplementedError


def rating_distribution(book_id: str) -> list[dict]:
    """FR-23 / pipeline P2."""
    raise NotImplementedError


def reviews_of_user(user_id: str) -> list[dict]:
    """FR-24."""
    raise NotImplementedError


def genre_stats(user_id: str) -> list[dict]:
    """FR-37 / pipeline P4."""
    raise NotImplementedError
