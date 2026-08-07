"""Run to create the test client, or re-run after editing .env to update it.
Usage: python seed_client.py
"""

from app.config import settings
from app.db import Base, engine, SessionLocal
from app.models import Client

Base.metadata.create_all(bind=engine)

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
    client.wa_phone_number_id = settings.wa_instance_id
    client.owner_notify_number = settings.owner_notify_number
    client.business_context = BUSINESS_CONTEXT
    db.commit()
    print(f"Updated test client id={client.id} from .env (instance_id={settings.wa_instance_id!r})")
else:
    client = Client(
        name=BUSINESS_NAME,
        wa_phone_number_id=settings.wa_instance_id,
        owner_notify_number=settings.owner_notify_number,
        business_context=BUSINESS_CONTEXT,
    )
    db.add(client)
    db.commit()
    print(f"Created test client id={client.id} from .env (instance_id={settings.wa_instance_id!r})")

db.close()
