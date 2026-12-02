# BookConnect

Proyecto final de Bases de Datos No Relacionales (ITESO). Librero digital con funciones sociales sobre 4 bases de datos.

| Base | Responsable | Archivo |
|---|---|---|
| MongoDB + ChromaDB | Valentina | `db/mongo.py`, `db/chroma.py` |
| Dgraph + integración | Alejandro | `db/dgraph_db.py`, `services.py` |
| Cassandra + interfaz | Erick | `db/cassandra_db.py`, `app.py` |

## Cómo correrlo

```bash
docker compose up -d
python -m venv .venv
.venv\Scripts\activate        # Windows  (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
streamlit run app.py
```

Puertos: Mongo 27017, Cassandra 9042, Dgraph 9080 (gRPC) / 8080, Ratel 8000, Chroma 8001.

## Reglas

- MongoDB genera `user_id` y `book_id`; las demás bases reutilizan esos ids.
- Cada quien implementa las funciones de su archivo **sin cambiar los nombres ni parámetros** acordados; `services.py` las llama.
- Evidencia de cada prueba de aceptación (captura o salida) en `evidence/FR-XX.png`.
- Trabajen en una rama propia y hagan Pull Request a `main`.
