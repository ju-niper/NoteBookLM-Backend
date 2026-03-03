import json
from datetime import datetime
from pydantic import BaseModel, field_validator


class SessionCreate(BaseModel):
    name: str


class SessionUpdate(BaseModel):
    name: str


class SessionResponse(BaseModel):
    id: str
    name: str
    summary: str | None = None
    suggested_questions: list[str] | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("suggested_questions", mode="before")
    @classmethod
    def parse_questions(cls, v: object) -> list[str] | None:
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                return parsed if isinstance(parsed, list) else None
            except Exception:
                return None
        return v  # type: ignore[return-value]
