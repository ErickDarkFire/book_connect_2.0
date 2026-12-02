"""Dgraph implementation of the graph adapter (Intermediate Revision, section 5).

Every write is an upsert block keyed by the MongoDB id (user_id, book_id,
genre_name), so the integration layer can retry any step without creating
duplicate nodes or edges. When an edge points to a node that is not in the
graph yet, a minimal node (id + type) is created; the next upsert_user or
upsert_book fills in the rest. MongoDB stays the source of truth.
"""

import json
from datetime import datetime, timezone

from .dgraph_adapter import LIKE_THRESHOLD, SHELF_EDGES, DgraphAdapter

USER = "User"
BOOK = "Book"


def _iso(value):
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def _vars(**values):
    return {f"${k}": str(v) for k, v in values.items()}


class PyDgraphAdapter(DgraphAdapter):
    enabled = True

    def __init__(self, host="localhost", grpc_port=9080, client=None):
        import pydgraph

        self._pydgraph = pydgraph
        self._stub = None
        if client is None:
            self._stub = pydgraph.DgraphClientStub(f"{host}:{grpc_port}")
            client = pydgraph.DgraphClient(self._stub)
        self.client = client

    # ------------------------------------------------------------------ helpers

    def close(self):
        if self._stub is not None:
            self._stub.close()

    def ensure_schema(self, reset=False):
        from ..schema.dgraph_schema import create_dgraph_schema

        create_dgraph_schema(self.client, reset=reset)

    def ping(self):
        return self.client.check_version()

    def _query(self, query, variables=None):
        txn = self.client.txn(read_only=True)
        try:
            response = txn.query(query, variables=variables)
            return json.loads(response.json)
        finally:
            txn.discard()

    def _upsert(self, query, mutations, variables=None):
        """Run one upsert block. `mutations` is a list of dicts with keys
        set_obj, del_obj, set_nquads, del_nquads and cond."""
        txn = self.client.txn()
        try:
            muts = [txn.create_mutation(**m) for m in mutations]
            request = txn.create_request(query=query, variables=variables, mutations=muts, commit_now=True)
            response = txn.do_request(request)
            return json.loads(response.json) if response.json else {}
        finally:
            txn.discard()

    # ------------------------------------------------------------------ nodes

    def upsert_user(self, user):
        node = {
            "uid": "uid(u)",
            "dgraph.type": USER,
            "user_id": user["_id"],
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
        }
        if user.get("created_at"):
            node["joined_at"] = _iso(user["created_at"])
        self._upsert(
            "query q($id: string) { u as var(func: eq(user_id, $id)) }",
            [{"set_obj": node}],
            _vars(id=user["_id"]),
        )

    def upsert_book(self, book):
        genres = list(dict.fromkeys(book.get("genres") or []))
        authors = list(book.get("authors") or [])
        params = {"id": book["_id"]}
        decl = ["$id: string"]
        blocks = ["b as var(func: eq(book_id, $id))"]
        for i, genre in enumerate(genres):
            params[f"g{i}"] = genre
            decl.append(f"$g{i}: string")
            blocks.append(f"g{i} as var(func: eq(genre_name, $g{i}))")
        query = f"query q({', '.join(decl)}) {{ {' '.join(blocks)} }}"

        node = {
            "uid": "uid(b)",
            "dgraph.type": BOOK,
            "book_id": book["_id"],
            "title": book["title"],
        }
        if authors:
            node["author"] = authors
        if book.get("published_year") is not None:
            node["published_year"] = int(book["published_year"])
        if genres:
            node["in_genre"] = [
                {"uid": f"uid(g{i})", "dgraph.type": "Genre", "genre_name": g} for i, g in enumerate(genres)
            ]
        # Lists (author, in_genre) are replaced, not appended: clear them first
        # when the book already exists, then write the new values.
        self._upsert(
            "query q($id: string) { b as var(func: eq(book_id, $id)) }",
            [{"del_nquads": "uid(b) <author> * .\nuid(b) <in_genre> * .", "cond": "@if(eq(len(b), 1))"}],
            _vars(id=book["_id"]),
        )
        self._upsert(query, [{"set_obj": node}], _vars(**params))

    def delete_user(self, user_id):
        query = """query q($id: string) {
          u as var(func: eq(user_id, $id)) {
            fr as ~follows
          }
        }"""
        self._upsert(
            query,
            [{
                "del_nquads": "uid(fr) <follows> uid(u) .\nuid(u) * * .",
                "cond": "@if(eq(len(u), 1))",
            }],
            _vars(id=user_id),
        )

    def delete_book(self, book_id):
        query = """query q($id: string) {
          b as var(func: eq(book_id, $id)) {
            l as ~likes
            r as ~has_read
            c as ~currently_reading
            w as ~wants_to_read
          }
        }"""
        self._upsert(
            query,
            [{
                "del_nquads": "\n".join([
                    "uid(l) <likes> uid(b) .",
                    "uid(r) <has_read> uid(b) .",
                    "uid(c) <currently_reading> uid(b) .",
                    "uid(w) <wants_to_read> uid(b) .",
                    "uid(b) * * .",
                ]),
                "cond": "@if(eq(len(b), 1))",
            }],
            _vars(id=book_id),
        )

    # ------------------------------------------------------------------ edges

    def _edge(self, user_id, predicate, target_id, target_kind, facets=None, delete=False, extra_deletes=()):
        target_key = "user_id" if target_kind == USER else "book_id"
        query = (
            "query q($a: string, $b: string) { "
            "a as var(func: eq(user_id, $a)) "
            f"b as var(func: eq({target_key}, $b)) }}"
        )
        variables = _vars(a=user_id, b=target_id)
        mutations = []
        removed = list(extra_deletes) + ([predicate] if delete else [])
        if removed:
            mutations.append({
                "del_nquads": "\n".join(f"uid(a) <{p}> uid(b) ." for p in removed),
                "cond": "@if(eq(len(a), 1) AND eq(len(b), 1))",
            })
        if not delete:
            edge = {"uid": "uid(b)", "dgraph.type": target_kind, target_key: target_id}
            for name, value in (facets or {}).items():
                edge[f"{predicate}|{name}"] = value
            mutations.append({
                "set_obj": {"uid": "uid(a)", "dgraph.type": USER, "user_id": user_id, predicate: edge},
            })
        self._upsert(query, mutations, variables)

    def follow(self, user_id, target_id):
        if user_id == target_id:
            raise ValueError("A user cannot follow themselves")
        self._edge(user_id, "follows", target_id, USER, facets={"since": _iso(None)})

    def unfollow(self, user_id, target_id):
        self._edge(user_id, "follows", target_id, USER, delete=True)

    def set_like(self, user_id, book_id, rating, at=None):
        rating = int(rating or 0)
        if rating <= 0:
            self._edge(user_id, "likes", book_id, BOOK, delete=True)
            return
        if rating > 5:
            raise ValueError("Rating must be between 1 and 5")
        self._edge(user_id, "likes", book_id, BOOK, facets={"rating": rating, "at": _iso(at)})

    def set_shelf(self, user_id, book_id, status, at=None):
        """Keep exactly one shelf edge per (user, book). status None removes all three."""
        if status is None:
            self._edge(user_id, "has_read", book_id, BOOK, delete=True,
                       extra_deletes=("wants_to_read", "currently_reading"))
            return
        if status not in SHELF_EDGES:
            raise ValueError(f"Status must be one of {tuple(SHELF_EDGES)}")
        predicate = SHELF_EDGES[status]
        others = tuple(p for p in SHELF_EDGES.values() if p != predicate)
        facets = {"finished_at": _iso(at)} if predicate == "has_read" else {"since": _iso(at)}
        self._edge(user_id, predicate, book_id, BOOK, facets=facets, extra_deletes=others)

    def clear_shelf(self, user_id, book_id):
        self.set_shelf(user_id, book_id, None)

    def mark_read(self, user_id, book_id, at=None):
        self.set_shelf(user_id, book_id, "read", at)

    def unmark_read(self, user_id, book_id):
        self._edge(user_id, "has_read", book_id, BOOK, delete=True)

    def remove_follows(self, user_id):
        """Remove every follows edge in and out of a user (account deactivation)."""
        query = """query q($id: string) {
          u as var(func: eq(user_id, $id)) {
            fr as ~follows
          }
        }"""
        self._upsert(
            query,
            [{"del_nquads": "uid(fr) <follows> uid(u) .\nuid(u) <follows> * .", "cond": "@if(eq(len(u), 1))"}],
            _vars(id=user_id),
        )

    # ------------------------------------------------------------------ reads

    def get_user_node(self, user_id):
        data = self._query(
            """query q($id: string) {
              u(func: eq(user_id, $id)) {
                user_id username display_name joined_at
                following: count(follows)
                followers: count(~follows)
                likes: count(likes)
                has_read: count(has_read)
              }
            }""",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        return rows[0] if rows else None

    def get_book_node(self, book_id):
        data = self._query(
            """query q($id: string) {
              b(func: eq(book_id, $id)) {
                book_id title author published_year
                genres: in_genre { genre_name }
                liked_by: count(~likes)
                read_by: count(~has_read)
              }
            }""",
            _vars(id=book_id),
        )
        rows = data.get("b", [])
        if not rows:
            return None
        row = rows[0]
        row["genres"] = sorted(g["genre_name"] for g in row.get("genres", []))
        return row

    def following(self, user_id):
        data = self._query(
            "query q($id: string) { u(func: eq(user_id, $id)) { follows { user_id } } }",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        return [f["user_id"] for f in rows[0].get("follows", [])] if rows else []

    def followers(self, user_id):
        data = self._query(
            "query q($id: string) { u(func: eq(user_id, $id)) { ~follows { user_id } } }",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        return [f["user_id"] for f in rows[0].get("~follows", [])] if rows else []

    def is_following(self, user_id, target_id):
        data = self._query(
            """query q($a: string, $b: string) {
              t as var(func: eq(user_id, $b))
              u(func: eq(user_id, $a)) { n: count(follows @filter(uid(t))) }
            }""",
            _vars(a=user_id, b=target_id),
        )
        rows = data.get("u", [])
        return bool(rows and rows[0].get("n", 0) > 0)

    def social_summary(self, user_id, limit=20):
        """D3: following and followers with their counts (@count + @reverse)."""
        data = self._query(
            f"""query q($id: string) {{
              u(func: eq(user_id, $id)) {{
                following_count: count(follows)
                followers_count: count(~follows)
                following: follows(first: {int(limit)}, orderasc: username) {{ user_id username display_name }}
                followers: ~follows(first: {int(limit)}, orderasc: username) {{ user_id username display_name }}
              }}
            }}""",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        if not rows:
            return {"following_count": 0, "followers_count": 0, "following": [], "followers": []}
        row = rows[0]
        return {
            "following_count": row.get("following_count", 0),
            "followers_count": row.get("followers_count", 0),
            "following": row.get("following", []),
            "followers": row.get("followers", []),
        }

    def shelf(self, user_id):
        """Book ids on each shelf edge of a user."""
        data = self._query(
            """query q($id: string) {
              u(func: eq(user_id, $id)) {
                wants_to_read { book_id }
                currently_reading { book_id }
                has_read { book_id }
              }
            }""",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        row = rows[0] if rows else {}
        return {status: [b["book_id"] for b in row.get(pred, [])] for status, pred in SHELF_EDGES.items()}

    def likes_of(self, user_id, min_rating=1):
        data = self._query(
            f"""query q($id: string) {{
              u(func: eq(user_id, $id)) {{
                likes @facets(ge(rating, {int(min_rating)})) @facets(rating) {{ book_id }}
              }}
            }}""",
            _vars(id=user_id),
        )
        rows = data.get("u", [])
        if not rows:
            return {}
        return {b["book_id"]: b.get("likes|rating") for b in rows[0].get("likes", [])}

    def similar_readers(self, user_id, limit=5):
        """D1: readers ranked by how many of my liked books (rating >= 4) they also liked."""
        data = self._query(
            f"""query q($id: string) {{
              var(func: eq(user_id, $id)) {{
                me as uid
                mine as likes @facets(ge(rating, {LIKE_THRESHOLD}))
              }}
              var(func: uid(mine)) {{
                ~likes @facets(ge(rating, {LIKE_THRESHOLD})) @filter(NOT uid(me)) {{ peers as uid }}
              }}
              var(func: uid(peers)) {{
                likes @facets(ge(rating, {LIKE_THRESHOLD})) @filter(uid(mine)) {{ one as math(1) }}
                shared as sum(val(one))
              }}
              similar(func: uid(peers), orderdesc: val(shared), first: {int(limit)}) {{
                user_id
                username
                display_name
                shared_books: val(shared)
              }}
            }}""",
            _vars(id=user_id),
        )
        rows = data.get("similar", [])
        rows.sort(key=lambda r: (-r.get("shared_books", 0), r.get("username", "")))
        return rows

    def recommend_books(self, user_id, limit=5):
        """D2: collaborative filtering. Books liked (rating >= 4) by readers who share my
        liked books, ranked by how many of those readers liked them. Books I already
        rated or have on any shelf are excluded."""
        data = self._query(
            f"""query q($id: string) {{
              var(func: eq(user_id, $id)) {{
                me as uid
                mine as likes @facets(ge(rating, {LIKE_THRESHOLD}))
              }}
              var(func: eq(user_id, $id)) {{
                rated as likes
                s1 as has_read
                s2 as currently_reading
                s3 as wants_to_read
              }}
              var(func: uid(mine)) {{
                ~likes @facets(ge(rating, {LIKE_THRESHOLD})) @filter(NOT uid(me)) {{ peers as uid }}
              }}
              var(func: uid(peers)) {{
                cand as likes @facets(ge(rating, {LIKE_THRESHOLD})) @filter(NOT uid(rated, s1, s2, s3))
              }}
              var(func: uid(cand)) {{
                score as count(~likes @facets(ge(rating, {LIKE_THRESHOLD})) @filter(uid(peers)))
              }}
              recs(func: uid(cand), orderdesc: val(score), first: {int(limit)}) {{
                book_id
                title
                author
                readers: val(score)
              }}
            }}""",
            _vars(id=user_id),
        )
        rows = data.get("recs", [])
        rows.sort(key=lambda r: (-r.get("readers", 0), r.get("title", "")))
        return rows

    def connection_path(self, user_id, target_id, max_hops=6):
        """D3: shortest chain of follows edges from one reader to another."""
        data = self._query(
            f"""query q($a: string, $b: string) {{
              A as var(func: eq(user_id, $a))
              B as var(func: eq(user_id, $b))
              path as shortest(from: uid(A), to: uid(B), depth: {int(max_hops)}) {{ follows }}
              hops(func: uid(path)) {{ uid user_id username }}
            }}""",
            _vars(a=user_id, b=target_id),
        )
        by_uid = {h["uid"]: h for h in data.get("hops", [])}
        paths = data.get("_path_", [])
        if not paths:
            return []
        chain, node = [], paths[0]
        while node:
            hop = by_uid.get(node["uid"])
            if hop:
                chain.append({"user_id": hop.get("user_id"), "username": hop.get("username")})
            nxt = node.get("follows")
            node = nxt[0] if isinstance(nxt, list) and nxt else nxt if isinstance(nxt, dict) else None
        return chain

    def counts(self):
        data = self._query(
            """{
              users(func: type(User)) { n: count(uid) }
              books(func: type(Book)) { n: count(uid) }
              genres(func: type(Genre)) { n: count(uid) }
              follows(func: has(follows)) { n: count(follows) }
              likes(func: has(likes)) { n: count(likes) }
              has_read(func: has(has_read)) { n: count(has_read) }
              currently_reading(func: has(currently_reading)) { c: count(currently_reading) }
              wants_to_read(func: has(wants_to_read)) { c: count(wants_to_read) }
            }"""
        )
        out = {}
        for key in ("users", "books", "genres"):
            rows = data.get(key, [])
            out[key] = rows[0]["n"] if rows else 0
        for key in ("follows", "likes", "has_read"):
            out[key] = sum(r.get("n", 0) for r in data.get(key, []))
        for key in ("currently_reading", "wants_to_read"):
            out[key] = sum(r.get("c", 0) for r in data.get(key, []))
        return out
