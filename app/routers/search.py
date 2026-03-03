import asyncio
import logging
import uuid
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ddgs import DDGS

from app.database import get_db, AsyncSessionLocal
from app.models.document import Document
from app.models.session import NotebookSession
from app.schemas.document import DocumentResponse
from app.schemas.search import ImportItem, ImportRequest, SearchRequest, SearchResponse, SearchResult
from app.services.document_service import process_web_document
from app.services.agent import update_session_overview_bg

router = APIRouter()
logger = logging.getLogger(__name__)


def _run_ddg_search(query: str, max_results: int) -> list[dict]:
    results = []
    with DDGS() as ddgs:
        for r in ddgs.text(query, max_results=max_results):
            results.append({
                "title": r.get("title", ""),
                "url": r.get("href", ""),
                "snippet": r.get("body", ""),
            })
    return results


async def _process_web_bg(document_id: str, url: str, session_id: str, filename: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            await process_web_document(db, document_id, url, session_id, filename)
    except Exception:
        # Prevent "Task exception was never retrieved" on background failures.
        logger.exception(
            "Web import failed",
            extra={"document_id": document_id, "url": url, "session_id": session_id},
        )
        return
    # Regenerate session overview once the web document is ready.
    try:
        await update_session_overview_bg(session_id)
    except Exception:
        logger.exception(
            "Session overview update failed after web import",
            extra={"session_id": session_id, "document_id": document_id},
        )


def _url_to_filename(url: str, title: str) -> str:
    if title.strip():
        clean = title.strip()[:80]
        return f"{clean} (web)"
    parsed = urlparse(url)
    return f"{parsed.netloc}{parsed.path}"[:80] or url[:80]


@router.post("/web", response_model=SearchResponse)
async def web_search(payload: SearchRequest):
    if not payload.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty")

    max_results = min(payload.max_results, 10)
    try:
        raw = await asyncio.to_thread(_run_ddg_search, payload.query, max_results)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Search failed: {str(e)}")

    results = [
        SearchResult(title=r["title"], url=r["url"], snippet=r["snippet"])
        for r in raw
        if r["url"]
    ]
    return SearchResponse(query=payload.query, results=results)


@router.post("/import", response_model=list[DocumentResponse])
async def import_urls(payload: ImportRequest, db: AsyncSession = Depends(get_db)):
    session_result = await db.execute(
        select(NotebookSession).where(NotebookSession.id == payload.session_id)
    )
    if not session_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Session not found")

    seen: set[str] = set()
    items: list[ImportItem] = []
    for item in payload.items[:10]:
        if item.url not in seen:
            seen.add(item.url)
            items.append(item)

    created: list[Document] = []

    for item in items:
        filename = _url_to_filename(item.url, item.title)

        doc = Document(
            id=str(uuid.uuid4()),
            session_id=payload.session_id,
            filename=filename,
            file_path=item.url,
            file_type="web",
            status="processing",
            created_at=datetime.utcnow(),
        )
        db.add(doc)
        created.append(doc)

    await db.commit()
    for doc in created:
        await db.refresh(doc)

    for doc in created:
        asyncio.create_task(
            _process_web_bg(doc.id, doc.file_path, payload.session_id, doc.filename)
        )

    return created
