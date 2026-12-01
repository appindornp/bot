"""Creates a test client for trying out the conversation logic in the
terminal (test_conversation.py) without any real WhatsApp/WAWP setup.
Usage: python seed_client.py

For a real business — one that actually needs to send/receive WhatsApp
messages — use the admin dashboard (/admin) instead, which also lets you
assign a WAWP account and upload knowledge base documents. This script only
covers the "does the bot logic work at all" step.
"""

from app.db import Base, engine, run_migrations, SessionLocal
from app.models import Client

Base.metadata.create_all(bind=engine)
run_migrations()

db = SessionLocal()

BUSINESS_NAME = "Kathmandu Momo House"
BUSINESS_CONTEXT = (
    "We sell momo (Nepali dumplings). Menu: Chicken Momo (Rs 180/plate), "
    "Buff Momo (Rs 160/plate), Veg Momo (Rs 140/plate). We do Jhol (soup) "
    "or Fried style. Delivery within Pokhara only, takes 30-45 minutes. "
    "Be friendly and use simple, warm language. Always confirm plate count "
    "and style (jhol/fried) before finalizing the order."
)

client = db.query(Client).filter_by(name=BUSINESS_NAME).first()
if client:
    client.business_context = BUSINESS_CONTEXT
    db.commit()
    print(f"Updated test client id={client.id}")
else:
    client = Client(
        name=BUSINESS_NAME,
        wa_phone_number_id="test-instance",
        owner_notify_number="0000000000",
        business_context=BUSINESS_CONTEXT,
    )
    db.add(client)
    db.commit()
    print(f"Created test client id={client.id}")

db.close()
