"""
Per-client RAG knowledge base, backed by a standalone Chroma server (run
separately: `chroma run --path ./chroma_data --port 8001`).

Isolation: one Chroma collection per client_id. This is the whole tenancy
boundary for retrieval — a query against client A's collection can never
surface client B's data, so there's no need for extra filtering logic here.

We compute embeddings ourselves (app/embeddings.py, via Gemini) rather than
using a Chroma-managed embedding function, so the same embedding call is
used consistently for both indexing and querying.
"""

import chromadb

from app.config import settings
from app.embeddings import embed_documents, embed_query

# Created lazily (not at import time) so the rest of the app — webhook,
# order flow, everything not touching RAG — still works if the Chroma
# server happens to be down or not started yet.
_client = None


def _get_client():
    global _client
    if _client is None:
        if settings.chroma_path:
            # Embedded mode (production): persisted to a mounted volume, no
            # separate Chroma service to run.
            _client = chromadb.PersistentClient(
                path=settings.chroma_path,
                settings=chromadb.Settings(anonymized_telemetry=False),
            )
        else:
            _client = chromadb.HttpClient(host=settings.chroma_host, port=settings.chroma_port)
    return _client


def _collection_name(client_id: int) -> str:
    return f"client_{client_id}"


def _get_collection(client_id: int):
    return _get_client().get_or_create_collection(name=_collection_name(client_id))


def index_chunks(client_id: int, source_id: int, filename: str, chunks: list[str]) -> None:
    """Embed and store chunks for one uploaded document. Call
    delete_source_chunks first if this filename was uploaded before, or
    the old and new versions will both show up in retrieval."""
    if not chunks:
        return
    vectors = embed_documents(chunks)
    collection = _get_collection(client_id)
    collection.add(
        ids=[f"{source_id}-{i}" for i in range(len(chunks))],
        embeddings=vectors,
        documents=chunks,
        metadatas=[{"source_id": source_id, "filename": filename, "chunk_index": i} for i in range(len(chunks))],
    )


def delete_source_chunks(client_id: int, source_id: int) -> None:
    collection = _get_collection(client_id)
    collection.delete(where={"source_id": source_id})


def query_relevant_chunks(client_id: int, query_text: str, top_k: int = 5) -> list[str]:
    """Return the top_k chunks most relevant to a customer's message. Empty
    list if the client has no indexed documents yet (fresh collection, or
    Chroma unreachable — RAG is best-effort, never crashes the reply path)."""
    try:
        collection = _get_collection(client_id)
        if collection.count() == 0:
            return []
        result = collection.query(query_embeddings=[embed_query(query_text)], n_results=top_k)
        return result["documents"][0] if result["documents"] else []
    except Exception as e:
        print(f"[knowledge_base] retrieval failed for client_id={client_id}: {e}")
        return []
