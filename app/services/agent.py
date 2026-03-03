import asyncio
import json
from datetime import datetime
from typing import AsyncIterator, TypedDict

from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, StateGraph

from app.config import settings
from app.core.pinecone_store import get_retriever

# ─── Delimiters (must stay in sync with the frontend) ─────────────────────────
# Order in every assistant message: answer → CITATIONS → FOLLOWUPS
CITATIONS_DELIMITER = "\n\n__CITATIONS_JSON__\n"
FOLLOWUPS_DELIMITER = "\n\n__FOLLOWUPS_JSON__\n"


# ─── LangGraph state ───────────────────────────────────────────────────────────

class RAGState(TypedDict):
    question: str
    session_id: str
    document_ids: list[str] | None
    history: list[dict]
    context: list[Document]
    answer: str
    citations: list[dict]


# ─── Helpers ───────────────────────────────────────────────────────────────────

def _strip_special_sections(content: str) -> str:
    """Remove CITATIONS and FOLLOWUPS JSON tails from a stored assistant message."""
    for delimiter in (CITATIONS_DELIMITER, FOLLOWUPS_DELIMITER):
        idx = content.find(delimiter)
        if idx != -1:
            content = content[:idx]
    return content


def _build_system_prompt(docs: list[Document]) -> str:
    if not docs:
        return (
            "You are a helpful research assistant. "
            "No relevant source documents were found for this question. "
            "Tell the user you could not find relevant information in their sources."
        )

    blocks = [
        f"[{i}] {doc.metadata.get('filename', 'unknown')}\n{doc.page_content}"
        for i, doc in enumerate(docs, 1)
    ]
    return (
        "You are a helpful research assistant. "
        "Answer the user's question grounded exclusively in the numbered sources below.\n"
        "Rules:\n"
        "- Place an inline citation immediately after each claim, e.g. [1] or [1][2].\n"
        "- Never invent information not present in the sources.\n"
        "- If asked to summarise, create a study guide, or generate FAQs, do so "
        "using only information from the sources and still cite inline.\n"
        "- Maintain conversation context across turns.\n\n"
        "Sources:\n" + "\n\n---\n\n".join(blocks)
    )


# ─── Async helpers for follow-ups & document welcome ──────────────────────────

def _valid_questions(raw: list) -> list[str]:
    """Return only non-empty, non-duplicate question strings (up to 3)."""
    seen: set[str] = set()
    out: list[str] = []
    for q in raw:
        s = str(q).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
        if len(out) == 3:
            break
    return out


async def _generate_followups_async(question: str, answer_text: str) -> list[str]:
    """Non-streaming call: generate 3 follow-up questions, with one retry."""
    llm = ChatOpenAI(
        model="gpt-4o",
        openai_api_key=settings.OPENAI_API_KEY,
        model_kwargs={"response_format": {"type": "json_object"}},
        temperature=0.7,
    )
    clean = _strip_special_sections(answer_text)[:2000]
    system = SystemMessage(content=(
        "You are a helpful assistant. "
        "Your task is to generate EXACTLY 3 specific, insightful follow-up questions "
        "that a curious user would naturally ask after reading the response below. "
        "Each question must be a complete sentence ending with '?', be non-empty, "
        "and be directly related to the content of the answer. "
        'Return ONLY valid JSON in this exact format: '
        '{"questions": ["First question?", "Second question?", "Third question?"]}'
    ))
    user = HumanMessage(content=f"User asked: {question}\n\nAssistant answered: {clean}")

    for _attempt in range(2):
        try:
            resp = await llm.ainvoke([system, user])
            data = json.loads(resp.content)
            qs = _valid_questions(data.get("questions", []))
            if len(qs) == 3:
                return qs
        except Exception:
            pass
    return []


async def generate_document_welcome(filename: str, raw_content: str) -> dict:
    """Generate a 2-3 sentence summary + 3 follow-up questions for an uploaded document."""
    llm = ChatOpenAI(
        model="gpt-4o",
        openai_api_key=settings.OPENAI_API_KEY,
        model_kwargs={"response_format": {"type": "json_object"}},
        temperature=0.5,
    )
    preview = raw_content[:8000]
    system = SystemMessage(content=(
        "You are a helpful research assistant. "
        "Given a document excerpt, produce TWO things: "
        "(1) a concise 2-3 sentence summary of the document's main topics, and "
        "(2) EXACTLY 3 interesting, specific questions a user might want to ask about it. "
        "Each question must be a complete sentence ending with '?'. "
        'Return ONLY valid JSON: {"summary": "...", "questions": ["Q1?", "Q2?", "Q3?"]}'
    ))
    user = HumanMessage(content=f"Document: {filename}\n\nContent:\n{preview}")

    for _attempt in range(2):
        try:
            resp = await llm.ainvoke([system, user])
            data = json.loads(resp.content)
            qs = _valid_questions(data.get("questions", []))
            summary = str(data.get("summary", "")).strip()
            if summary and len(qs) == 3:
                return {"summary": summary, "questions": qs}
        except Exception:
            pass
    return {"summary": "", "questions": []}


# ─── Session-level overview (summary + questions across all sources) ──────────

async def generate_session_overview(
    doc_pairs: list[tuple[str, str]],
) -> dict:
    """Generate a combined summary + 3 questions from a list of (filename, content) pairs."""
    if not doc_pairs:
        return {"summary": "", "questions": []}
    # Distribute the ~8 000-char budget evenly across documents
    per_doc = max(800, 8000 // len(doc_pairs))
    blocks = [f"[{fn}]\n{content[:per_doc]}" for fn, content in doc_pairs]
    composite = "\n\n---\n\n".join(blocks)
    n = len(doc_pairs)
    label = (
        ", ".join(fn for fn, _ in doc_pairs[:3])
        + (f" +{n - 3} more" if n > 3 else "")
    )
    return await generate_document_welcome(label, composite)


async def update_session_overview_bg(session_id: str) -> None:
    """Regenerate and persist session summary + suggested_questions from all ready docs."""
    from sqlalchemy import select
    from app.database import AsyncSessionLocal
    from app.models.document import Document
    from app.models.session import NotebookSession

    async with AsyncSessionLocal() as db:
        docs_result = await db.execute(
            select(Document)
            .where(Document.session_id == session_id, Document.status == "ready")
            .order_by(Document.created_at.asc())
        )
        docs = docs_result.scalars().all()
        if not docs:
            return

        pairs = [(d.filename, d.raw_content or "") for d in docs]
        overview = await generate_session_overview(pairs)
        summary = overview.get("summary", "").strip()
        questions = overview.get("questions", [])
        if not summary:
            return

        sess_result = await db.execute(
            select(NotebookSession).where(NotebookSession.id == session_id)
        )
        session = sess_result.scalar_one_or_none()
        if session:
            session.summary = summary
            session.suggested_questions = json.dumps(questions)
            session.updated_at = datetime.utcnow()
            await db.commit()


# ─── Streaming RAG response ────────────────────────────────────────────────────

async def stream_rag_response(
    question: str,
    session_id: str,
    history: list[dict],
    document_ids: list[str] | None = None,
) -> AsyncIterator[str]:
    llm = ChatOpenAI(
        model="gpt-4o",
        openai_api_key=settings.OPENAI_API_KEY,
        streaming=True,
    )

    # 1. Retrieve relevant chunks
    retriever = get_retriever(session_id, document_ids=document_ids)
    # Run sync retriever in a worker thread to avoid blocking the event loop.
    context_docs = await asyncio.to_thread(retriever.invoke, question)

    # 2. Build message chain (system + history + current question)
    messages: list = [SystemMessage(content=_build_system_prompt(context_docs))]
    for msg in history[-20:]:
        text = _strip_special_sections(msg["content"])
        if msg["role"] == "user":
            messages.append(HumanMessage(content=text))
        else:
            messages.append(AIMessage(content=text))
    messages.append(HumanMessage(content=question))

    # 3. Stream the answer
    full_answer = ""
    async for chunk in llm.astream(messages):
        if chunk.content:
            full_answer += chunk.content
            yield chunk.content

    # 4. Emit citations that actually appear in the answer
    citations = [
        {
            "id": str(i),
            "filename": doc.metadata.get("filename", "unknown"),
            "document_id": doc.metadata.get("document_id", ""),
            "chunk_index": int(doc.metadata.get("chunk_index", 0)),
            "chunk_text": doc.page_content[:500],
        }
        for i, doc in enumerate(context_docs, 1)
        if f"[{i}]" in full_answer
    ]
    if citations:
        yield CITATIONS_DELIMITER + json.dumps(citations)

    # 5. Generate and emit follow-up questions
    followups = await _generate_followups_async(question, full_answer)
    if followups:
        yield FOLLOWUPS_DELIMITER + json.dumps(followups)


# ─── LangGraph compiled graph (batch / non-streaming use) ─────────────────────

class _BatchState(TypedDict):
    question: str
    session_id: str
    document_ids: list[str] | None
    history: list[dict]
    context: list[Document]
    answer: str


def _build_batch_graph():
    llm = ChatOpenAI(model="gpt-4o", openai_api_key=settings.OPENAI_API_KEY)

    async def retrieve(state: _BatchState) -> _BatchState:
        retriever = get_retriever(state["session_id"], state.get("document_ids"))
        docs = await asyncio.to_thread(retriever.invoke, state["question"])
        return {**state, "context": docs}

    async def generate(state: _BatchState) -> _BatchState:
        msgs: list = [SystemMessage(content=_build_system_prompt(state["context"]))]
        for msg in state.get("history", [])[-20:]:
            text = _strip_special_sections(msg["content"])
            if msg["role"] == "user":
                msgs.append(HumanMessage(content=text))
            else:
                msgs.append(AIMessage(content=text))
        msgs.append(HumanMessage(content=state["question"]))
        response = await llm.ainvoke(msgs)
        return {**state, "answer": response.content}

    g = StateGraph(_BatchState)
    g.add_node("retrieve", retrieve)
    g.add_node("generate", generate)
    g.set_entry_point("retrieve")
    g.add_edge("retrieve", "generate")
    g.add_edge("generate", END)
    return g.compile()


rag_graph = _build_batch_graph()
