import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

os.environ["MONGO_DB"] = os.getenv("TEST_MONGO_DB", "bookconnect_test")
os.environ["CASSANDRA_KEYSPACE"] = os.getenv("TEST_CASSANDRA_KEYSPACE", "bookconnect_test")
os.environ["CHROMA_BOOKS_COLLECTION"] = "books_test"
os.environ["CHROMA_PASSAGES_COLLECTION"] = "passages_test"
os.environ["DGRAPH_ENABLED"] = "false"

import pytest  # noqa: E402

from tests.requirements import REQUIREMENTS  # noqa: E402

RESULTS_DIR = Path(__file__).parent / "results"
OUTCOMES = {}


class FakeLLM:
    configured = True

    def __init__(self):
        self.calls = []

    def generate(self, system, prompt, max_tokens=600):
        self.calls.append((system, prompt))
        return "Based on the passages [1], the closest match is described there."


@pytest.fixture(scope="session")
def svc():
    from bookconnect.schema.create_all import create_all
    from bookconnect.services.app_service import build_service

    create_all(reset=True)
    return build_service()


@pytest.fixture(scope="session")
def catalog(svc):
    from bookconnect.data.catalog import BOOKS

    wanted = [
        "The Hobbit", "A Wizard of Earthsea", "Dune", "Project Hail Mary", "The Martian", "And Then There Were None",
        "Gone Girl", "The Murder of Roger Ackroyd", "The Shining", "Mexican Gothic", "Atomic Habits",
        "Designing Data-Intensive Applications", "Harry Potter and the Sorcerer's Stone",
    ]
    out = {}
    for title, authors, genres, year, pages, description in BOOKS:
        if title in wanted:
            out[title] = svc.add_book(title, authors, genres, description, year, pages)["book"]
    return out


@pytest.fixture
def make_user(svc):
    def _make(prefix="tu"):
        name = f"{prefix}_{uuid4().hex[:8]}"
        return svc.create_user(name, f"{name}@example.com", "Test User")["user"]

    return _make


@pytest.fixture
def fake_llm(svc):
    original = svc.llm
    svc.llm = FakeLLM()
    yield svc.llm
    svc.llm = original


def pytest_configure(config):
    config.addinivalue_line("markers", "req(ids): requirement ids covered by the test")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    marker = item.get_closest_marker("req")
    if not marker:
        return
    if report.when == "call" or (report.when == "setup" and report.failed):
        status = "PASS" if report.passed else "FAIL"
        detail = "" if report.passed else str(report.longrepr)[-400:]
        for rid in marker.args:
            entry = OUTCOMES.setdefault(rid, {"status": "PASS", "tests": [], "detail": ""})
            entry["tests"].append(item.name)
            if status == "FAIL":
                entry["status"] = "FAIL"
                entry["detail"] = detail


def pytest_sessionfinish(session, exitstatus):
    if not OUTCOMES:
        return
    rows = []
    for req in REQUIREMENTS:
        found = OUTCOMES.get(req["id"])
        if found:
            status = found["status"]
        elif req["mode"] == "manual":
            status = "MANUAL"
        elif req["mode"] == "dgraph":
            status = "PENDING (Dgraph)"
        else:
            status = "NOT RUN"
        rows.append(
            {
                "id": req["id"],
                "status": status,
                "tests": found["tests"] if found else [],
                "detail": found["detail"] if found else "",
            }
        )
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (RESULTS_DIR / "acceptance_results.json").write_text(
        json.dumps({"generated_at": stamp, "results": rows}, indent=2), encoding="utf-8"
    )
    lines = [f"# Acceptance test results ({stamp})", "", "| ID | Status | Tests |", "|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['id']} | {row['status']} | {', '.join(row['tests'])} |")
    (RESULTS_DIR / "acceptance_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
