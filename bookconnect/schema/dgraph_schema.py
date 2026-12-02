"""DQL schema of the BookConnect graph (Intermediate Revision, section 5.2).

Dgraph keeps only what is needed to traverse relationships: the MongoDB ids,
a few searchable attributes and the edges. Everything else stays in MongoDB.
"""

DGRAPH_SCHEMA = """
user_id: string @index(exact) @upsert .
username: string @index(hash, term) .
display_name: string @index(term) .
joined_at: dateTime @index(day) .

book_id: string @index(exact) @upsert .
title: string @index(term, fulltext) .
author: [string] @index(term) .
published_year: int @index(int) .

genre_name: string @index(exact) @upsert .

follows: [uid] @reverse @count .
likes: [uid] @reverse @count .
has_read: [uid] @reverse @count .
currently_reading: [uid] @reverse .
wants_to_read: [uid] @reverse .
in_genre: [uid] @reverse .

type User {
  user_id
  username
  display_name
  joined_at
  follows
  likes
  has_read
  currently_reading
  wants_to_read
}

type Book {
  book_id
  title
  author
  published_year
  in_genre
}

type Genre {
  genre_name
}
"""


def create_dgraph_schema(client, reset=False):
    import pydgraph

    if reset:
        client.alter(pydgraph.Operation(drop_all=True))
    client.alter(pydgraph.Operation(schema=DGRAPH_SCHEMA))
