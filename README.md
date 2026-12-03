# BookConnect

Personal digital bookshelf with social features, built on four NoSQL databases for the NoSQL Data Bases course (ITESO).

| Database | Paradigm | Used for | Owner |
|---|---|---|---|
| MongoDB | Document | users, books, reading lists, reviews, aggregations | Valentina Alejandra Delgado Soberano |
| ChromaDB | Vector | semantic search, similar books, recommendations, RAG | Valentina Alejandra Delgado Soberano |
| Cassandra | Wide column | activity history and timelines | Erick Eduardo Rodriguez Gomez |
| Dgraph | Graph | follows, likes, has_read, similar readers | Alejandro Ortega |

The Streamlit interface and the command line client belong to Erick. The Dgraph part and the integration layer belong to Alejandro: `bookconnect/services/dgraph_impl.py` is the only file he has to implement (see "Dgraph integration").

## Prerequisites

- Python 3.11 or 3.12 (the Cassandra driver does not support newer versions reliably). On Python 3.12 the standard
  `asyncore` module no longer exists, so `requirements.txt` installs `pyasyncore` (only on 3.12 and later);
  without it the Cassandra driver cannot connect.
- Docker and Docker Compose
- About 2 GB of free disk space (the embedding model and the images)
- Optional: an Anthropic API key for the question-answering feature (RAG). Without it the feature still retrieves and shows sources.

## Installation

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # edit only if your ports or keys differ
```

## Start the databases

```bash
docker compose up -d mongodb cassandra chromadb dgraph ratel
```

If port 27017 is already used by another MongoDB container, set `MONGO_PORT=27018` and `MONGO_URI=mongodb://localhost:27018` in `.env`. Cassandra needs about a minute to be ready (`docker compose ps` shows `healthy`). Dgraph listens on 8080 (HTTP) and 9080 (gRPC); Ratel, its web UI, is on http://localhost:8002 (connect it to `http://localhost:8080`). Set `DGRAPH_ENABLED=true` in `.env` to use it.

To run ChromaDB without Docker, set `CHROMA_MODE=persistent` in `.env`; data is then stored in `CHROMA_PATH`.

## Create the schemas and load the data

```bash
python -m bookconnect.client.cli health
python -m bookconnect.schema.create_all          # add --reset to start from scratch
python -m bookconnect.data.load_all
```

The loader creates 12 readers, 40 books, 132 shelf entries, 55 reviews, about 450 activity events and the vectors of all books and review passages. Dates are generated relative to the day you run it. With `DGRAPH_ENABLED=true` it also rebuilds the graph: user, book and genre nodes, follows, likes (with the rating facet) and the three shelf edges. The Dgraph CSV files (`follows.csv`, `likes.csv`, `has_read.csv`) in `bookconnect/data/seed/` are a reduced view of the same data for Ratel.

## Run the client

Web interface:

```bash
streamlit run bookconnect/client/streamlit_app.py
```

Command line (examples):

```bash
python -m bookconnect.client.cli users
python -m bookconnect.client.cli shelf lucia_m --status read
python -m bookconnect.client.cli add lucia_m "Dune" currently_reading
python -m bookconnect.client.cli rate lucia_m "Dune" 5 --text "Brilliant world-building"
python -m bookconnect.client.cli search "a mystery with an unexpected ending"
python -m bookconnect.client.cli search "haunted house" --genre Horror --from-year 2000
python -m bookconnect.client.cli similar "Dune"
python -m bookconnect.client.cli recommend lucia_m
python -m bookconnect.client.cli timeline lucia_m --limit 20
python -m bookconnect.client.cli timeline lucia_m --type RATING_SUBMITTED
python -m bookconnect.client.cli history lucia_m "Dune"
python -m bookconnect.client.cli ask "Which book is about a detective in a quiet village?"
python -m bookconnect.client.cli stats lucia_m
python -m bookconnect.client.cli top --genre Fantasy
```

## Tests and evidence

```bash
python -m pytest tests/test_unit.py                # no databases needed
python -m pytest tests/test_dgraph.py              # needs only Dgraph (skipped if it is down)
python -m pytest                                   # needs the four databases running
```

The acceptance tests use separate structures (`bookconnect_test` in MongoDB and Cassandra, `books_test` and `passages_test` in ChromaDB) and write their results to `tests/results/acceptance_results.md` and `.json`. Each test is tagged with the requirement ids it covers (`tests/requirements.py`).

Evidence for the report:

```bash
python -m bookconnect.scripts.explain_queries      # MongoDB explain() with and without index
python -m bookconnect.scripts.explain_cassandra    # Cassandra query tracing
python -m bookconnect.scripts.calibrate_threshold  # picks SEMANTIC_MAX_DISTANCE for ChromaDB
```

## Folder structure

```
bookconnect/
  config.py, connections.py        settings from environment variables, connections to the engines
  schema/                          MongoDB validators and indexes, Cassandra tables, Chroma collections, Dgraph DQL schema
  data/                            catalog, seed generator, seed files, loader
  repositories/                    one module per database (queries and writes)
  services/                        orchestration, embeddings, RAG, LLM, Dgraph adapter
  client/                          Streamlit app and command line client
  scripts/                         explain and calibration scripts
tests/                             unit tests, acceptance tests, requirements catalog, results
docs/                              project kickoff and intermediate revision (design and 37 requirements)
```

## How the databases cooperate

MongoDB is the source of truth. Every user and book has a single id (`usr_...`, `bk_...`) used in all databases. When a reader acts, `services/app_service.py` writes MongoDB first and then the others, and returns a per-database report. A failure in a secondary database does not undo the MongoDB write and is reported to the caller.

- Add to shelf / move / remove: MongoDB reading_lists, Cassandra event and status history, Dgraph shelf edge (wants_to_read, currently_reading or has_read; the old one is swapped).
- Rate or review: MongoDB reviews and rating summary, ChromaDB review passage and rating metadata, Dgraph likes edge with the rating as facet, Cassandra events.
- Follow / unfollow: Dgraph follows edge, MongoDB follower counters, Cassandra event.
- New or edited book: MongoDB, ChromaDB embedding and description passage, Dgraph Book and Genre nodes.
- Every activity event is copied to the home feed of the actor's followers (fan-out on write; follower ids come from Dgraph `~follows`). The copies are stored in the Cassandra table `home_feed_by_user` and read with `CassandraRepo.home_feed`.
- Follower and following counters live in MongoDB (`users.stats.followers_count` / `following_count`, kept by `MongoRepo.increment_follow_counters`); Dgraph stays the store of record for the edges.
- If you already had the databases created before these two tables/fields existed, run `python -m bookconnect.schema.create_all` once more (no `--reset`) to create `home_feed_by_user` and update the MongoDB validator, then `python -m bookconnect.data.load_all` to rebuild the counters and the feed.

Steps that depend on functions another module has not implemented yet are skipped; `BookConnectService.pending_integrations()` lists them (it is empty when `increment_follow_counters`, `deactivate_user`, `fan_out_event` and `home_feed` are all implemented, as they are now).

## Dgraph integration (Alejandro)

Dgraph stores only what is needed to traverse relationships (Intermediate Revision, section 5): `User`, `Book` and `Genre` nodes keyed by the MongoDB ids, and the edges `follows`, `likes` (facets `rating`, `at`), `has_read` (facet `finished_at`), `currently_reading`, `wants_to_read` and `in_genre`.

| File | Content |
|---|---|
| `schema/dgraph_schema.py` | DQL schema: indexes `exact`/`hash`/`term`/`fulltext`/`int`/`day`, `@upsert`, `@reverse`, `@count` |
| `services/dgraph_adapter.py` | Interface used by the application and the null adapter used when `DGRAPH_ENABLED=false` |
| `services/dgraph_impl.py` | `PyDgraphAdapter` (pydgraph): idempotent upserts and the queries D1, D2 and D3 |
| `services/app_service.py` | Integration layer: coordinates the four databases on every action |

Every write is an upsert keyed by `user_id` / `book_id`, so a failed step can be retried without duplicates. Likes keep every rating as a facet; similar readers and recommendations only use ratings of 4 or more.

Graph queries available in the service:

| Method | Requirement | Query |
|---|---|---|
| `social_summary(user_id)` | FR-27 | D3: followers and following with `count(follows)` / `count(~follows)` |
| `what_is_reading(user_id, target_id)` | FR-28 | follows check in Dgraph + Currently Reading list in MongoDB |
| `similar_readers(user_id)` | FR-29 | D1: readers ranked by shared liked books |
| `graph_recommendations(user_id)` | FR-30 | D2: books liked by similar readers, excluding rated and shelf books |
| `connection_path(user_id, target_id)` | D3 | `shortest` path over `follows` |
| `deactivate_user(user_id)` | FR-05 | flags the account in MongoDB, removes every follows edge of the user and corrects the counters of the readers that were connected to it |

To enable it: `docker compose up -d dgraph ratel`, set `DGRAPH_ENABLED=true`, then run `python -m bookconnect.schema.create_all` and `python -m bookconnect.data.load_all`.

## Known limitations

- There is no distributed transaction across the databases; consistency is eventual and failures are reported, not retried.
- The RAG feature needs `ANTHROPIC_API_KEY`; `LLM_MODEL` selects the model.
- The distance threshold for "nothing relevant" must be calibrated with `calibrate_threshold.py` for your embedding model.
- The seed reviews are synthetic.
