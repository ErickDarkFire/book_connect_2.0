from .. import connections
from ..config import get_settings
from ..repositories.chroma_repo import ChromaRepo
from ..services.embeddings import Embedder

IN_DOMAIN = [
    "a mystery with an unexpected ending",
    "a space survival story with humor",
    "a gloomy haunted house",
    "a practical guide to building better habits",
    "a magical school for young wizards",
]
OUT_OF_DOMAIN = [
    "how to change a car tire",
    "best pizza recipe with mozzarella",
    "football scores of last weekend",
    "tax filing deadline for freelancers",
]


def run():
    settings = get_settings()
    repo = ChromaRepo(
        connections.chroma_client(), Embedder(settings.embedding_model),
        settings.chroma_books_collection, settings.chroma_passages_collection,
    )
    print(f"model={settings.embedding_model} metric=cosine threshold={settings.semantic_max_distance}")
    for group, queries in (("IN DOMAIN", IN_DOMAIN), ("OUT OF DOMAIN", OUT_OF_DOMAIN)):
        print(f"\n{group}")
        for q in queries:
            best = repo.search(q, 1)
            distance = best[0]["distance"] if best else None
            verdict = "kept" if distance is not None and distance <= settings.semantic_max_distance else "rejected"
            title = best[0]["metadata"]["title"] if best else "-"
            print(f"  {distance}  {verdict:<8} {q}  ->  {title}")
    print("\nPick SEMANTIC_MAX_DISTANCE between the largest in-domain distance and the smallest out-of-domain one.")


if __name__ == "__main__":
    run()
