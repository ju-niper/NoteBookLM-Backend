from datetime import datetime
from pydantic import BaseModel


class ChatRequest(BaseModel):
    session_id: str
    content: str
    document_ids: list[str] | None = None


class MessageResponse(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}
