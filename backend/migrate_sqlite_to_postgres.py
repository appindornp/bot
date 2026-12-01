"""
One-time copy of the local SQLite database (bot.db) into a fresh Postgres
database — e.g. the Railway Postgres plugin — so businesses, connected
channels, chats, orders and leads carry over to production.

Usage (from backend/, with the venv active):

    python migrate_sqlite_to_postgres.py "<postgres url>"

Use the Postgres plugin's DATABASE_PUBLIC_URL (Railway > Postgres >
Variables): the plain DATABASE_URL only works inside Railway's network.

Safe by default: refuses to run if the target already has businesses in
it, so it can't double-import over a live database. Pass --force to
override (rows with clashing ids will then fail).

Note: the knowledge base (Chroma) isn't in SQLite — re-upload documents
from /admin after deploying.
"""

import sys

from sqlalchemy import create_engine, inspect, select, text

SOURCE_URL = "sqlite:///./bot.db"
BATCH = 500


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    if len(args) != 1:
        print(__doc__)
        sys.exit(1)

    target_url = args[0]
    for prefix in ("postgres://", "postgresql://"):
        if target_url.startswith(prefix):
            target_url = "postgresql+psycopg://" + target_url[len(prefix):]

    # Bring the source up to the current schema first (new columns etc.),
    # using the app's own migration code pointed at the SQLite file.
    import os

    os.environ["DATABASE_URL"] = SOURCE_URL
    from app.db import Base, run_migrations, engine as source_engine  # noqa: E402
    import app.models  # noqa: F401,E402  (registers every table on Base)

    Base.metadata.create_all(bind=source_engine)
    run_migrations()

    target_engine = create_engine(target_url)
    Base.metadata.create_all(bind=target_engine)

    with target_engine.connect() as conn:
        existing = conn.execute(text("SELECT COUNT(*) FROM clients")).scalar()
    if existing and not force:
        sys.exit(f"Target already has {existing} business(es) in 'clients' — refusing to import. Use --force to override.")

    source_tables = set(inspect(source_engine).get_table_names())
    with source_engine.connect() as src, target_engine.begin() as dst:
        # sorted_tables = parents before children, so foreign keys hold.
        for table in Base.metadata.sorted_tables:
            if table.name not in source_tables:
                continue
            source_cols = {c["name"] for c in inspect(source_engine).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in source_cols]
            rows = src.execute(select(*cols)).mappings().all()
            for i in range(0, len(rows), BATCH):
                dst.execute(table.insert(), [dict(r) for r in rows[i : i + BATCH]])
            print(f"{table.name}: {len(rows)} rows")

        if target_engine.dialect.name == "postgresql":
            # Explicit ids were inserted, so move each id sequence past them
            # or the next new row would collide.
            for table in Base.metadata.sorted_tables:
                if "id" in table.columns:
                    dst.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table.name}), 0) + 1, false)"
                    ))

    print("Done.")


if __name__ == "__main__":
    main()
