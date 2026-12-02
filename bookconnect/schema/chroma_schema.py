def create_chroma_schema(client, settings, reset=False):
    names = [settings.chroma_books_collection, settings.chroma_passages_collection]
    for name in names:
        if reset:
            try:
                client.delete_collection(name)
            except Exception:
                pass
        client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"})
    return names
