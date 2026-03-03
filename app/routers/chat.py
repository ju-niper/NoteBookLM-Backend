import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db, AsyncSessionLocal
from app.models.message import Message
from app.models.session import NotebookSession
from app.schemas.message import ChatRequest, MessageResponse
from app.services.agent import stream_rag_response

router = APIRouter()


@router.get("/history/{session_id}", response_model=list[MessageResponse])
async def get_history(session_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at.asc())
    )
    return result.scalars().all()


@router.post("/message")
async def send_message(payload: ChatRequest, db: AsyncSession = Depends(get_db)):
    session_result = await db.execute(
        select(NotebookSession).where(NotebookSession.id == payload.session_id)
    )
    if not session_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Session not found")

    # Fetch history BEFORE saving the new user message so we don't include it twice.
    history_result = await db.execute(
        select(Message)
        .where(Message.session_id == payload.session_id)
        .order_by(Message.created_at.asc())
    )
    history = [
        {"role": msg.role, "content": msg.content}
        for msg in history_result.scalars().all()
    ]

    user_message = Message(
        id=str(uuid.uuid4()),
        session_id=payload.session_id,
        role="user",
        content=payload.content,
        created_at=datetime.utcnow(),
    )
    db.add(user_message)
    await db.commit()

    # Capture primitives only — do NOT capture the request `db` session,
    # as it will be closed by FastAPI once this handler returns.
    session_id = payload.session_id
    content = payload.content
    document_ids = payload.document_ids or None

    async def generate():
        full_response = ""
        async for token in stream_rag_response(
            content, session_id, history, document_ids
        ):
            full_response += token
            yield token

        async with AsyncSessionLocal() as stream_db:
            assistant_message = Message(
                id=str(uuid.uuid4()),
                session_id=session_id,
                role="assistant",
                # Store the full response including the citations JSON suffix so
                # history is available for future turns.
                content=full_response,
                created_at=datetime.utcnow(),
            )
            stream_db.add(assistant_message)
            await stream_db.commit()

    return StreamingResponse(generate(), media_type="text/plain")


@router.delete("/history/{session_id}", status_code=204)
async def clear_history(session_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Message).where(Message.session_id == session_id)
    )
    messages = result.scalars().all()
    for msg in messages:
        await db.delete(msg)
    await db.commit()
