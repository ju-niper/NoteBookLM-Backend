import asyncio
import os
import uuid
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import (
    PyPDFLoader,
    Docx2txtLoader,
    TextLoader,
)
from langchain_core.documents import Document as LCDocument
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.config import settings
from app.core.pinecone_store import get_vector_store, get_pinecone_client
from app.models.document import Document

text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=1000,
    chunk_overlap=200,
)


def _load_pptx(file_path: str) -> list[LCDocument]:
    from pptx import Presentation
    prs = Presentation(file_path)
    texts = []
    for slide_num, slide in enumerate(prs.slides, start=1):
        slide_text = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                slide_text.append(shape.text.strip())
        if slide_text:
            texts.append(LCDocument(
                page_content="\n".join(slide_text),
                metadata={"slide": slide_num},
            ))
    return texts


def _load_xlsx(file_path: str) -> list[LCDocument]:
    import openpyxl
    wb = openpyxl.load_workbook(file_path, data_only=True)
    docs = []
    for sheet in wb.worksheets:
        rows = []
        for row in sheet.iter_rows(values_only=True):
            row_text = "\t".join(str(cell) for cell in row if cell is not None)
            if row_text.strip():
                rows.append(row_text)
        if rows:
            docs.append(LCDocument(
                page_content="\n".join(rows),
                metadata={"sheet": sheet.title},
            ))
    return docs


LOADERS = {
    ".pdf": lambda p: PyPDFLoader(p).load(),
    ".docx": lambda p: Docx2txtLoader(p).load(),
    ".doc": lambda p: Docx2txtLoader(p).load(),
    ".txt": lambda p: TextLoader(p, autodetect_encoding=True).load(),
    ".md": lambda p: TextLoader(p, autodetect_encoding=True).load(),
    ".pptx": _load_pptx,
    ".xlsx": _load_xlsx,
    ".xls": _load_xlsx,
}


def _load_document(file_path: str) -> list[LCDocument]:
    ext = Path(file_path).suffix.lower()
    loader_fn = LOADERS.get(ext)
    if loader_fn:
        return loader_fn(file_path)
    return TextLoader(file_path, autodetect_encoding=True).load()

def _sanitize_text(s: str) -> str:
    if not s:
        return s
    # remove NUL and other weird control chars except \n \t \r
    s = s.replace("\x00", "")
    s = "".join(ch for ch in s if ch in ("\n", "\r", "\t") or ord(ch) >= 32)
    return s


async def process_document(
    db: AsyncSession,
    document_id: str,
    file_path: str,
    session_id: str,
    filename: str,
) -> None:
    try:
        # File parsing uses sync libraries; offload to a thread.
        docs = await asyncio.to_thread(_load_document, file_path)

        raw_content = _sanitize_text("\n\n".join(d.page_content for d in docs).strip())

        chunks = await asyncio.to_thread(text_splitter.split_documents, docs)

        for i, chunk in enumerate(chunks):
            chunk.metadata.update({
                "document_id": document_id,
                "session_id": session_id,
                "filename": filename,
                "chunk_index": i,
            })

        if chunks:
            vector_store = get_vector_store()
            ids = [f"{document_id}_{i}" for i in range(len(chunks))]
            # Pinecone upsert is sync; run in thread.
            await asyncio.to_thread(vector_store.add_documents, chunks, ids=ids)

        result = await db.execute(select(Document).where(Document.id == document_id))
        doc = result.scalar_one_or_none()
        if doc:
            doc.status = "ready"
            doc.raw_content = raw_content
            await db.commit()

    except Exception as e:
        result = await db.execute(select(Document).where(Document.id == document_id))
        doc = result.scalar_one_or_none()
        if doc:
            doc.status = "error"
            await db.commit()
        raise e


async def process_web_document(
    db: AsyncSession,
    document_id: str,
    url: str,
    session_id: str,
    filename: str,
) -> None:
    try:
        from langchain_community.document_loaders import WebBaseLoader
        loader = WebBaseLoader(web_paths=[url], requests_per_second=1)
        # Avoid warning from loader and identify crawler requests.
        user_agent = os.getenv("USER_AGENT", "NotebookLM/1.0 (+https://local)")
        loader.requests_kwargs = {
            "timeout": 15,
            "headers": {"User-Agent": user_agent},
        }
        # Web scraping loader is sync and network-bound.
        # Retry transient connection failures before marking as error.
        docs: list[LCDocument] = []
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                docs = await asyncio.to_thread(loader.load)
                if docs:
                    break
            except Exception as e:
                last_error = e
                if attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                continue

        if not docs:
            if last_error:
                raise last_error
            raise RuntimeError("No content fetched from URL")

        raw_content = "\n\n".join(d.page_content for d in docs).strip()
        chunks = await asyncio.to_thread(text_splitter.split_documents, docs)

        for i, chunk in enumerate(chunks):
            chunk.metadata.update({
                "document_id": document_id,
                "session_id": session_id,
                "filename": filename,
                "chunk_index": i,
                "source_url": url,
            })

        if chunks:
            vector_store = get_vector_store()
            ids = [f"{document_id}_{i}" for i in range(len(chunks))]
            await asyncio.to_thread(vector_store.add_documents, chunks, ids=ids)

        result = await db.execute(select(Document).where(Document.id == document_id))
        doc = result.scalar_one_or_none()
        if doc:
            doc.status = "ready"
            doc.raw_content = raw_content
            await db.commit()

    except Exception as e:
        result = await db.execute(select(Document).where(Document.id == document_id))
        doc = result.scalar_one_or_none()
        if doc:
            doc.status = "error"
            await db.commit()
        raise e


async def delete_document_vectors(document_id: str) -> None:
    pc = get_pinecone_client()
    index = pc.Index(settings.PINECONE_INDEX_NAME)
    await asyncio.to_thread(index.delete, filter={"document_id": document_id})


def save_upload_file(file_content: bytes, filename: str) -> tuple[str, str]:
    upload_dir = Path(settings.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)

    file_ext = Path(filename).suffix.lower()
    unique_name = f"{uuid.uuid4()}{file_ext}"
    file_path = upload_dir / unique_name
    file_path.write_bytes(file_content)

    return str(file_path), file_ext.lstrip(".")
