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

- Python 3.11 or 3.12 (the Cassandra driver does not support newer versions reliably)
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
docker compose up -d mongodb cassandra chromadb
```

If port 27017 is already used by another MongoDB container, set `MONGO_PORT=27018` and `MONGO_URI=mongodb://localhost:27018` in `.env`. Cassandra needs about a minute to be ready (`docker compose ps` shows `healthy`). The Dgraph container is defined in the same file (`docker compose up -d dgraph`).

To run ChromaDB without Docker, set `CHROMA_MODE=persistent` in `.env`; data is then stored in `CHROMA_PATH`.

## Create the schemas and load the data

```bash
python -m bookconnect.client.cli health
python -m bookconnect.schema.create_all          # add --reset to start from scratch
python -m bookconnect.data.load_all
```

The loader creates 12 readers, 40 books, 132 shelf entries, 55 reviews, about 450 activity events and the vectors of all books and review passages. Dates are generated relative to the day you run it. The Dgraph CSV files (`follows.csv`, `likes.csv`, `has_read.csv`) are in `bookconnect/data/seed/`.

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
python -m pytest                                   # needs the three databases running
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
  schema/                          MongoDB validators and indexes, Cassandra tables, Chroma collections
  data/                            catalog, seed generator, seed files, loader
  repositories/                    one module per database (queries and writes)
  services/                        orchestration, embeddings, RAG, LLM, Dgraph adapter
  client/                          Streamlit app and command line client
  scripts/                         explain and calibration scripts
tests/                             unit tests, acceptance tests, requirements catalog, results
```

## How the databases cooperate

MongoDB is the source of truth. Every user and book has a single id (`usr_...`, `bk_...`) used in all databases. When a reader acts, `services/app_service.py` writes MongoDB first and then the others, and returns a per-database report. A failure in a secondary database does not undo the MongoDB write and is reported to the caller.

- Add to shelf: MongoDB reading_lists, Cassandra event and status history, Dgraph has_read when status is Read.
- Rate or review: MongoDB reviews and rating summary, ChromaDB review passage and rating metadata, Dgraph likes (rating 4 or 5), Cassandra events.
- New book: MongoDB, ChromaDB embedding and description passage, Dgraph node.

## Dgraph integration (Alejandro)

`services/dgraph_adapter.py` defines the interface the application calls (`upsert_user`, `follow`, `following`, `set_like`, `mark_read`, `similar_readers`, `recommend_books`, and so on). Until Dgraph is implemented the application uses a null adapter. To finish the integration:

1. Implement `PyDgraphAdapter` in `services/dgraph_impl.py` with pydgraph.
2. Create the DQL schema and load `follows.csv`, `likes.csv` and `has_read.csv`.
3. Set `DGRAPH_ENABLED=true`.

With the adapter enabled, following, the "readers I follow" timeline and graph-based recommendations start working with no change to the rest of the code.

## Known limitations

- There is no distributed transaction across the databases; consistency is eventual and failures are reported, not retried.
- The RAG feature needs `ANTHROPIC_API_KEY`; `LLM_MODEL` selects the model.
- The distance threshold for "nothing relevant" must be calibrated with `calibrate_threshold.py` for your embedding model.
- The seed reviews are synthetic.
