from functools import lru_cache

from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore
from pinecone import Pinecone

from app.config import settings


@lru_cache(maxsize=1)
def get_pinecone_client() -> Pinecone:
    return Pinecone(api_key=settings.PINECONE_API_KEY)


@lru_cache(maxsize=1)
def get_embeddings() -> OpenAIEmbeddings:
    return OpenAIEmbeddings(
        model="text-embedding-3-small",
        openai_api_key=settings.OPENAI_API_KEY,
    )


def get_vector_store() -> PineconeVectorStore:
    pc = get_pinecone_client()
    index = pc.Index(settings.PINECONE_INDEX_NAME)
    return PineconeVectorStore(index=index, embedding=get_embeddings())


def get_retriever(session_id: str, document_ids: list[str] | None = None, k: int = 5):
    store = get_vector_store()
    if document_ids:
        filter_ = {"document_id": {"$in": document_ids}}
    else:
        filter_ = {"session_id": session_id}
    return store.as_retriever(search_kwargs={"k": k, "filter": filter_})
