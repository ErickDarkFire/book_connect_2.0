from dataclasses import dataclass, field

from .llm import LLMNotConfigured

NO_ANSWER = "I couldn't find anything relevant to that question in the BookConnect catalog or reviews."
LLM_OFF = "The language model is not configured (set ANTHROPIC_API_KEY). These are the passages I retrieved."
LLM_FAILED = "The language model could not be reached. These are the passages I retrieved."

SYSTEM_PROMPT = (
    "You are the BookConnect reading assistant. Answer the reader's question using only the numbered passages "
    "provided. Cite the passages you use as [1], [2], and so on. If the passages do not contain enough "
    "information, say that you do not have enough information instead of guessing. Keep the answer under 150 words."
)


@dataclass
class RagResult:
    answer: str
    sources: list = field(default_factory=list)
    used_llm: bool = False
    status: str = "answered"


def source_label(passage):
    meta = passage["metadata"]
    title = meta.get("title", "Unknown book")
    if meta.get("kind") == "review":
        return f"Review of \"{title}\" by @{meta.get('username', 'reader')} ({meta.get('rating', '?')}/5)"
    return f"Catalog description of \"{title}\""


def build_prompt(question, passages):
    blocks = []
    for index, passage in enumerate(passages, start=1):
        blocks.append(f"[{index}] {source_label(passage)}\n{passage['document']}")
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def answer_question(chroma, question, llm, k=4, max_distance=0.75):
    question = (question or "").strip()
    if not question:
        return RagResult(answer="Please type a question.", status="empty_question")
    retrieved = chroma.retrieve_passages(question, k)
    relevant = [p for p in retrieved if p["distance"] <= max_distance]
    if not relevant:
        return RagResult(answer=NO_ANSWER, sources=[], used_llm=False, status="no_relevant_passages")
    sources = [
        {
            "n": index,
            "label": source_label(p),
            "book_id": p["metadata"].get("book_id"),
            "distance": p["distance"],
            "text": p["document"],
        }
        for index, p in enumerate(relevant, start=1)
    ]
    try:
        text = llm.generate(SYSTEM_PROMPT, build_prompt(question, relevant))
    except LLMNotConfigured:
        return RagResult(answer=LLM_OFF, sources=sources, used_llm=False, status="llm_not_configured")
    except Exception:
        return RagResult(answer=LLM_FAILED, sources=sources, used_llm=False, status="llm_error")
    return RagResult(answer=text, sources=sources, used_llm=True, status="answered")
