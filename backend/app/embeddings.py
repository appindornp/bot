"""
Embeddings for the RAG knowledge base, via Gemini's free-tier embedding API
(no separate paid embedding provider needed — GEMINI_API_KEY is already
required for the chat model in bot_engine.py).

task_type matters for retrieval quality: documents get indexed with
"RETRIEVAL_DOCUMENT", queries get embedded with "RETRIEVAL_QUERY" — Gemini's
embedding model optimizes each differently even for the same text.
"""

from google import genai
from google.genai import types as genai_types

from app.config import settings

EMBEDDING_MODEL = "gemini-embedding-001"

# Gemini's embed_content endpoint rejects overly large batches; chunking
# requests keeps us well under that limit regardless of document size.
_BATCH_SIZE = 100

_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None


def _require_client() -> genai.Client:
    if _client is None:
        raise RuntimeError("GEMINI_API_KEY is not set — required for embeddings (app/embeddings.py).")
    return _client


def embed_documents(texts: list[str]) -> list[list[float]]:
    """Embed chunks being indexed into the knowledge base."""
    return _embed(texts, task_type="RETRIEVAL_DOCUMENT")


def embed_query(text: str) -> list[float]:
    """Embed a customer's incoming message for similarity search."""
    return _embed([text], task_type="RETRIEVAL_QUERY")[0]


def _embed(texts: list[str], task_type: str) -> list[list[float]]:
    client = _require_client()
    vectors: list[list[float]] = []
    for i in range(0, len(texts), _BATCH_SIZE):
        batch = texts[i : i + _BATCH_SIZE]
        response = client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=batch,
            config=genai_types.EmbedContentConfig(task_type=task_type),
        )
        vectors.extend(e.values for e in response.embeddings)
    return vectors
