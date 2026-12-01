"""
Shared "take an uploaded file, turn it into indexed knowledge base chunks"
logic — used by the JSON API (main.py), the admin dashboard (main.py), and
the CLI tool (ingest_document.py). Kept in one place so all three stay in
sync on the "re-upload replaces the old version" behavior.
"""

from sqlalchemy.orm import Session

from app.document_parser import parse_file
from app.knowledge_base import delete_source_chunks, index_chunks
from app.models import KnowledgeSource


def ingest_file(db: Session, client_id: int, filename: str, content: bytes) -> KnowledgeSource:
    # Re-uploading the same filename replaces the old version rather than
    # accumulating duplicates in retrieval results.
    for old in db.query(KnowledgeSource).filter_by(client_id=client_id, filename=filename).all():
        delete_source_chunks(client_id, old.id)
        db.delete(old)
    db.commit()

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    source = KnowledgeSource(client_id=client_id, filename=filename, file_type=ext, status="processing")
    db.add(source)
    db.commit()
    db.refresh(source)

    try:
        chunks = parse_file(filename, content)
        index_chunks(client_id, source.id, filename, chunks)
        source.status = "indexed"
        source.chunk_count = len(chunks)
    except Exception as e:
        source.status = "failed"
        source.error = str(e)
    db.commit()

    return source
