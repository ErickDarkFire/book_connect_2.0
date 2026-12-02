from datetime import datetime, timezone

from bookconnect.data.generate_seed import build_seed
from bookconnect.repositories import cassandra_repo as cr
from bookconnect.repositories.chroma_repo import book_metadata, build_where, slug
from bookconnect.repositories.mongo_repo import summarize_explain
from bookconnect.services import rag


class FakeChroma:
    def __init__(self, rows):
        self.rows = rows

    def retrieve_passages(self, question, k):
        return self.rows


class FakeLLM:
    def __init__(self):
        self.calls = 0

    def generate(self, system, prompt, max_tokens=600):
        self.calls += 1
        return "answer"


def passage(distance, kind="review"):
    return {
        "id": "p1",
        "distance": distance,
        "document": "A passage text",
        "metadata": {"kind": kind, "book_id": "bk_001", "title": "Dune", "username": "ana", "rating": 5},
    }


def test_bucket_helpers():
    moment = datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert cr.bucket_for(moment) == "2026-01"
    assert cr.previous_bucket("2026-01") == "2025-12"
    assert cr.recent_buckets(moment, 3) == ["2026-01", "2025-12", "2025-11"]
    start = datetime(2025, 11, 3, tzinfo=timezone.utc)
    assert cr.buckets_between(start, moment) == ["2026-01", "2025-12", "2025-11"]


def test_describe_event():
    event = {"event_type": "RATING_SUBMITTED", "book_title": "Dune", "details": {"rating": "5"}}
    assert cr.describe_event(event) == 'rated "Dune" 5/5'


def test_chroma_helpers():
    assert slug("Science Fiction") == "science_fiction"
    assert build_where() is None
    assert build_where("Horror") == {"genre_horror": True}
    assert build_where("Horror", 2000, None) == {"$and": [{"genre_horror": True}, {"year": {"$gte": 2000}}]}
    meta = book_metadata({"title": "T", "authors": ["A"], "genres": ["Horror", "Gothic"], "published_year": 2020})
    assert meta["genre_gothic"] is True and meta["primary_genre"] == "Horror"


def test_rag_no_relevant_passages_skips_llm():
    llm = FakeLLM()
    result = rag.answer_question(FakeChroma([passage(0.95)]), "unrelated", llm, 4, 0.75)
    assert result.status == "no_relevant_passages"
    assert result.answer == rag.NO_ANSWER
    assert llm.calls == 0


def test_rag_with_relevant_passages_lists_sources():
    llm = FakeLLM()
    result = rag.answer_question(FakeChroma([passage(0.4), passage(0.9)]), "question", llm, 4, 0.75)
    assert result.used_llm and llm.calls == 1
    assert len(result.sources) == 1 and result.sources[0]["n"] == 1
    assert "Review of" in result.sources[0]["label"]


def test_seed_integrity():
    seed = build_seed()
    user_ids = {u["_id"] for u in seed["users"]}
    book_ids = {b["_id"] for b in seed["books"]}
    assert len(user_ids) == 12 and len(book_ids) == 40
    assert all(e["user_id"] in user_ids and e["book_id"] in book_ids for e in seed["reading_lists"])
    assert all(r["rating"] in (1, 2, 3, 4, 5) for r in seed["reviews"])
    assert len({(e["user_id"], e["book_id"]) for e in seed["reading_lists"]}) == len(seed["reading_lists"])
    assert all(f["follower_id"] != f["followee_id"] for f in seed["follows"])


def test_summarize_explain():
    explain = {
        "queryPlanner": {"winningPlan": {"stage": "FETCH", "inputStage": {"stage": "IXSCAN"}}},
        "executionStats": {"totalKeysExamined": 3, "totalDocsExamined": 3, "nReturned": 3, "executionTimeMillis": 0},
    }
    summary = summarize_explain(explain)
    assert summary["stages"] == ["FETCH", "IXSCAN"] and summary["docs_examined"] == 3
