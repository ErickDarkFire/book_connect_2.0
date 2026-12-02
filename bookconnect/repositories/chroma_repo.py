import re

import numpy as np


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def book_document(book):
    return ". ".join(
        [
            book["title"],
            "by " + ", ".join(book["authors"]),
            "Genres: " + ", ".join(book["genres"]),
            book["description"],
        ]
    )


def book_metadata(book):
    summary = book.get("rating_summary") or {}
    metadata = {
        "title": book["title"],
        "authors": ", ".join(book["authors"]),
        "primary_genre": book["genres"][0],
        "year": int(book["published_year"]),
        "avg_rating": float(summary.get("avg", 0.0)),
        "ratings_count": int(summary.get("count", 0)),
    }
    for genre in book["genres"]:
        metadata["genre_" + slug(genre)] = True
    return metadata


def build_where(genre=None, year_from=None, year_to=None):
    conditions = []
    if genre:
        conditions.append({"genre_" + slug(genre): True})
    if year_from is not None:
        conditions.append({"year": {"$gte": int(year_from)}})
    if year_to is not None:
        conditions.append({"year": {"$lte": int(year_to)}})
    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


def _rows(result, max_distance=None):
    out = []
    ids = result["ids"][0]
    distances = result["distances"][0]
    metadatas = result["metadatas"][0]
    documents = result["documents"][0]
    for item_id, distance, metadata, document in zip(ids, distances, metadatas, documents):
        distance = float(distance)
        if max_distance is not None and distance > max_distance:
            continue
        out.append(
            {
                "id": item_id,
                "distance": round(distance, 4),
                "similarity": round(1.0 - distance, 4),
                "metadata": metadata or {},
                "document": document,
            }
        )
    return out


class ChromaRepo:
    def __init__(self, client, embedder, books_name, passages_name):
        self.embedder = embedder
        self.books = client.get_or_create_collection(name=books_name, metadata={"hnsw:space": "cosine"})
        self.passages = client.get_or_create_collection(name=passages_name, metadata={"hnsw:space": "cosine"})

    def upsert_book(self, book):
        text = book_document(book)
        self.books.upsert(
            ids=[book["_id"]],
            documents=[text],
            embeddings=self.embedder.embed([text]),
            metadatas=[book_metadata(book)],
        )

    def upsert_books(self, books):
        books = list(books)
        if not books:
            return
        texts = [book_document(b) for b in books]
        self.books.upsert(
            ids=[b["_id"] for b in books],
            documents=texts,
            embeddings=self.embedder.embed(texts),
            metadatas=[book_metadata(b) for b in books],
        )

    def set_rating_metadata(self, book_id, avg, count):
        got = self.books.get(ids=[book_id], include=["metadatas"])
        if not got["ids"]:
            return False
        metadata = dict(got["metadatas"][0])
        metadata["avg_rating"] = float(avg)
        metadata["ratings_count"] = int(count)
        self.books.update(ids=[book_id], metadatas=[metadata])
        return True

    def search(self, query, n=5, genre=None, year_from=None, year_to=None, max_distance=None):
        total = self.books.count()
        if total == 0:
            return []
        kwargs = {
            "query_embeddings": self.embedder.embed([query]),
            "n_results": min(n, total),
            "include": ["metadatas", "documents", "distances"],
        }
        where = build_where(genre, year_from, year_to)
        if where:
            kwargs["where"] = where
        return _rows(self.books.query(**kwargs), max_distance)

    def _embedding_of(self, book_id):
        got = self.books.get(ids=[book_id], include=["embeddings"])
        embeddings = got.get("embeddings")
        if embeddings is None or len(embeddings) == 0:
            return None
        return np.asarray(embeddings[0], dtype=float)

    def similar_to(self, book_id, n=5):
        vector = self._embedding_of(book_id)
        if vector is None:
            return []
        total = self.books.count()
        result = self.books.query(
            query_embeddings=[vector.tolist()],
            n_results=min(n + 1, total),
            include=["metadatas", "documents", "distances"],
        )
        return [row for row in _rows(result) if row["id"] != book_id][:n]

    def recommend_from(self, liked_ids, exclude_ids, n=5):
        liked_ids = list(liked_ids)
        if not liked_ids:
            return []
        got = self.books.get(ids=liked_ids, include=["embeddings"])
        vectors = got.get("embeddings")
        if vectors is None or len(vectors) == 0:
            return []
        centroid = np.mean(np.asarray(vectors, dtype=float), axis=0)
        norm = np.linalg.norm(centroid)
        if norm == 0:
            return []
        centroid = centroid / norm
        exclude = set(exclude_ids) | set(liked_ids)
        total = self.books.count()
        result = self.books.query(
            query_embeddings=[centroid.tolist()],
            n_results=min(n + len(exclude), total),
            include=["metadatas", "documents", "distances"],
        )
        return [row for row in _rows(result) if row["id"] not in exclude][:n]

    def upsert_passage(self, passage_id, text, metadata):
        self.passages.upsert(
            ids=[passage_id],
            documents=[text],
            embeddings=self.embedder.embed([text]),
            metadatas=[metadata],
        )

    def upsert_passages(self, items):
        items = list(items)
        if not items:
            return
        texts = [item["text"] for item in items]
        self.passages.upsert(
            ids=[item["id"] for item in items],
            documents=texts,
            embeddings=self.embedder.embed(texts),
            metadatas=[item["metadata"] for item in items],
        )

    def delete_passage(self, passage_id):
        self.passages.delete(ids=[passage_id])

    def retrieve_passages(self, question, k=4):
        total = self.passages.count()
        if total == 0:
            return []
        result = self.passages.query(
            query_embeddings=self.embedder.embed([question]),
            n_results=min(k, total),
            include=["metadatas", "documents", "distances"],
        )
        return _rows(result)

    def delete_book_vectors(self, book_id):
        self.books.delete(ids=[book_id])
        self.passages.delete(where={"book_id": book_id})

    def has_book(self, book_id):
        return bool(self.books.get(ids=[book_id])["ids"])

    def counts(self):
        return {"books": self.books.count(), "passages": self.passages.count()}
