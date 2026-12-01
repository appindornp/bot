"""
Index one file into a client's RAG knowledge base directly, without going
through the dashboard's upload form — handy for quick local testing.

Requires a Chroma server running: `chroma run --path ./chroma_data --port 8001`

Usage: python ingest_document.py <client_id> <path/to/file.xlsx|.docx|.pdf|.txt|.csv>
"""

import sys

from app.db import run_migrations, SessionLocal
from app.ingestion_service import ingest_file
from app.models import Client

run_migrations()

if len(sys.argv) != 3:
    print("Usage: python ingest_document.py <client_id> <path/to/file>")
    raise SystemExit(1)

client_id, path = int(sys.argv[1]), sys.argv[2]
filename = path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]

db = SessionLocal()

client = db.query(Client).filter_by(id=client_id).first()
if not client:
    print(f"No client with id={client_id}. Create one via the admin dashboard (/admin) first, or check the id.")
    raise SystemExit(1)

with open(path, "rb") as f:
    content = f.read()

source = ingest_file(db, client_id, filename, content)

if source.status == "indexed":
    print(f"Done. client={client.name!r} now has {source.chunk_count} chunks from {filename!r} (source id={source.id}).")
else:
    print(f"Indexing failed: {source.error}")
    raise SystemExit(1)

db.close()
