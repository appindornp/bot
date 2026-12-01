from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings

_is_sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    # Managed Postgres drops idle connections; check before reuse.
    pool_pre_ping=not _is_sqlite,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _add_missing_columns(inspector, table: str, columns: dict[str, str]) -> None:
    """ALTER TABLE ... ADD COLUMN for each column not already present.
    No-op for tables that don't exist yet (create_all makes them complete)."""
    if table not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns(table)}
    with engine.begin() as conn:
        for name, ddl in columns.items():
            if name not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def run_migrations():
    """Base.metadata.create_all only creates tables that don't exist yet —
    it never alters an existing table. There's no Alembic in this project
    yet, so new columns on existing tables (like clients.wawp_account_id)
    are added here by hand, guarded so it's a no-op once already applied.

    Call this AFTER Base.metadata.create_all(bind=engine) — brand new
    tables (users, channels) are already created by that point; this only
    needs to ALTER existing tables and backfill data."""
    inspector = inspect(engine)
    if "clients" not in inspector.get_table_names():
        return  # fresh DB — Base.metadata.create_all already created the up-to-date schema

    client_columns = {col["name"] for col in inspector.get_columns("clients")}
    if "wawp_account_id" not in client_columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE clients ADD COLUMN wawp_account_id INTEGER REFERENCES wawp_accounts(id)"))

    # WhatsApp Cloud cost controls (app/whatsapp_policy.py) and structured
    # orders — plain ADD COLUMNs, no backfill needed (NULL/defaults are fine).
    _add_missing_columns(inspector, "clients", {
        "wa_monthly_service_limit": "INTEGER DEFAULT 1000",
        "wa_monthly_template_limit": "INTEGER DEFAULT 0",
        "wa_owner_alert_template": "TEXT",
        "wa_template_language": "TEXT DEFAULT 'en'",
    })
    _add_missing_columns(inspector, "conversations", {
        "last_customer_message_at": "TIMESTAMP",
        "attention_reason": "TEXT",
    })
    # orders.seen_at drives the "new order" badge. Orders that existed
    # before it did were already handled by the owner (over WhatsApp
    # alerts), so mark them seen rather than flooding the badge on upgrade.
    if "orders" in inspector.get_table_names() and "seen_at" not in {c["name"] for c in inspector.get_columns("orders")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE orders ADD COLUMN seen_at TIMESTAMP"))
            conn.execute(text("UPDATE orders SET seen_at = COALESCE(created_at, CURRENT_TIMESTAMP)"))
    _add_missing_columns(inspector, "orders", {
        "items_json": "TEXT",
        "delivery_phone": "TEXT",
        "delivery_address": "TEXT",
        "payment_method": "TEXT",
        "delivery_charge": "FLOAT",
        "total": "FLOAT",
        "updated_at": "TIMESTAMP",
    })

    if "channels" in inspector.get_table_names():
        channel_columns = {col["name"] for col in inspector.get_columns("channels")}
        with engine.begin() as conn:
            if "access_token" not in channel_columns:
                conn.execute(text("ALTER TABLE channels ADD COLUMN access_token TEXT"))
            if "token_expires_at" not in channel_columns:
                conn.execute(text("ALTER TABLE channels ADD COLUMN token_expires_at TIMESTAMP"))
            if "pin" not in channel_columns:
                conn.execute(text("ALTER TABLE channels ADD COLUMN pin TEXT"))
            if "display_name" not in channel_columns:
                conn.execute(text("ALTER TABLE channels ADD COLUMN display_name TEXT"))

    conversation_columns = {col["name"] for col in inspector.get_columns("conversations")}
    with engine.begin() as conn:
        if "channel_id" not in conversation_columns:
            conn.execute(text("ALTER TABLE conversations ADD COLUMN channel_id INTEGER REFERENCES channels(id)"))
        if "assignee_type" not in conversation_columns:
            conn.execute(text("ALTER TABLE conversations ADD COLUMN assignee_type TEXT DEFAULT 'ai'"))
        if "assigned_user_id" not in conversation_columns:
            conn.execute(text("ALTER TABLE conversations ADD COLUMN assigned_user_id INTEGER REFERENCES users(id)"))

    # Backfill: every Client with a *real* WhatsApp instance gets a matching
    # Channel row (if it doesn't have one yet), and every conversation of
    # that client without a channel_id gets pointed at it. Safe to re-run —
    # both steps are no-ops once already applied. Excludes signup's
    # "pending-<uuid>" placeholder (main.py) — that's not a real instance,
    # just a stand-in until the business connects one from the dashboard.
    with engine.begin() as conn:
        clients = conn.execute(
            text("SELECT id, wa_phone_number_id FROM clients WHERE wa_phone_number_id IS NOT NULL AND wa_phone_number_id NOT LIKE 'pending-%'")
        ).all()
        for client_id, instance_id in clients:
            existing = conn.execute(
                text("SELECT id FROM channels WHERE client_id = :cid AND type = 'whatsapp' AND external_id = :ext"),
                {"cid": client_id, "ext": instance_id},
            ).first()
            if existing:
                channel_id = existing[0]
            else:
                conn.execute(
                    text("INSERT INTO channels (client_id, type, external_id, created_at) VALUES (:cid, 'whatsapp', :ext, CURRENT_TIMESTAMP)"),
                    {"cid": client_id, "ext": instance_id},
                )
                # Re-select rather than lastrowid, which Postgres drivers don't provide.
                channel_id = conn.execute(
                    text("SELECT id FROM channels WHERE client_id = :cid AND type = 'whatsapp' AND external_id = :ext"),
                    {"cid": client_id, "ext": instance_id},
                ).scalar_one()
            conn.execute(
                text("UPDATE conversations SET channel_id = :chid WHERE client_id = :cid AND channel_id IS NULL"),
                {"chid": channel_id, "cid": client_id},
            )
