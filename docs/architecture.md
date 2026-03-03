# NotebookLM Backend Architecture

## Overview

FastAPI backend with RAG pipeline powered by LangGraph, OpenAI, and Pinecone.

## Components

- **FastAPI** — REST API with streaming chat endpoint
- **PostgreSQL** — Stores sessions, document metadata, and chat messages
- **Pinecone** — Vector store for document chunks and semantic search
- **LangGraph** — RAG agent (retrieve → generate)
- **OpenAI** — `text-embedding-3-small` for embeddings, `gpt-4o` for generation

## Session Overview Fields

Each session stores:

- `summary` (text)
- `suggested_questions` (JSON array string)

These fields are regenerated when a new source (file or web) finishes processing.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/sessions` | List all sessions |
| POST | `/api/sessions` | Create session |
| PATCH | `/api/sessions/{id}` | Rename session |
| DELETE | `/api/sessions/{id}` | Delete session |
| GET | `/api/documents/{session_id}` | List documents in session |
| POST | `/api/documents/upload` | Upload document (multipart) |
| GET | `/api/documents/{document_id}/content` | Get source raw content |
| DELETE | `/api/documents/{id}` | Delete document + Pinecone vectors |
| POST | `/api/search/web` | Search web links |
| POST | `/api/search/import` | Import web links to sources |
| POST | `/api/chat/message` | Send message (streaming response) |
| GET | `/api/chat/history/{session_id}` | Get chat history |
| DELETE | `/api/chat/history/{session_id}` | Clear chat history |

## Setup

1. Copy `.env.example` to `.env` and fill in credentials
2. Run `alembic upgrade head` to create database tables
3. Create a Pinecone index named per `PINECONE_INDEX_NAME` (dimension: 1536, metric: cosine)
4. Start with `uvicorn app.main:app --reload`

## Notes

- Web import runs in background tasks and handles transient network retries.
- Chat responses include inline citations and follow-up questions.
