from datetime import datetime
from pydantic import BaseModel


class DocumentResponse(BaseModel):
    id: str
    session_id: str
    filename: str
    file_type: str
    file_path: str
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentContentResponse(BaseModel):
    id: str
    filename: str
    raw_content: str
