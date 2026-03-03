from pydantic import BaseModel


class SearchRequest(BaseModel):
    query: str
    max_results: int = 10


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]


class ImportItem(BaseModel):
    url: str
    title: str = ""


class ImportRequest(BaseModel):
    session_id: str
    items: list[ImportItem]
