import asyncio
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db, AsyncSessionLocal
from app.models.document import Document
from app.models.session import NotebookSession
from app.schemas.document import DocumentResponse, DocumentContentResponse
from app.services.document_service import (
    delete_document_vectors,
    process_document,
    save_upload_file,
)
from app.services.agent import update_session_overview_bg

router = APIRouter()
logger = logging.getLogger(__name__)


async def _process_document_bg(
    document_id: str,
    file_path: str,
    session_id: str,
    filename: str,
) -> None:
    """Process document, then generate a welcome summary + follow-up questions."""
    try:
        async with AsyncSessionLocal() as db:
            await process_document(db, document_id, file_path, session_id, filename)

            # Fetch the freshly-processed document to get its raw_content
            result = await db.execute(select(Document).where(Document.id == document_id))
            doc = result.scalar_one_or_none()

            if doc and doc.status == "ready" and doc.raw_content:
                # Regenerate the session-level overview (summary + questions) from
                # all ready documents. This runs in its own session context.
                try:
                    await update_session_overview_bg(session_id)
                except Exception:
                    logger.exception(
                        "Session overview update failed after upload",
                        extra={"session_id": session_id, "document_id": document_id},
                    )
    except Exception:
        logger.exception(
            "Document processing failed",
            extra={"session_id": session_id, "document_id": document_id, "file_path": file_path},
        )


@router.get("/{session_id}", response_model=list[DocumentResponse])
async def list_documents(session_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Document)
        .where(Document.session_id == session_id)
        .order_by(Document.created_at.desc())
    )
    return result.scalars().all()


@router.post("/upload", response_model=DocumentResponse, status_code=201)
async def upload_document(
    session_id: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    session_result = await db.execute(
        select(NotebookSession).where(NotebookSession.id == session_id)
    )
    if not session_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Session not found")

    content = await file.read()
    file_path, file_type = save_upload_file(content, file.filename)

    document = Document(
        id=str(uuid.uuid4()),
        session_id=session_id,
        filename=file.filename,
        file_path=file_path,
        file_type=file_type,
        status="processing",
        created_at=datetime.utcnow(),
    )
    db.add(document)
    await db.commit()
    await db.refresh(document)

    doc_id = document.id
    asyncio.create_task(
        _process_document_bg(doc_id, file_path, session_id, file.filename)
    )

    return document


@router.get("/{document_id}/content", response_model=DocumentContentResponse)
async def get_document_content(document_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentContentResponse(
        id=document.id,
        filename=document.filename,
        raw_content=document.raw_content or "",
    )


@router.delete("/{document_id}", status_code=204)
async def delete_document(document_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Document).where(Document.id == document_id))
    document = result.scalar_one_or_none()
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    await delete_document_vectors(document_id)
    await db.delete(document)
    await db.commit()
