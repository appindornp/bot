from fastapi import FastAPI, Request, Response, Depends
from sqlalchemy.orm import Session

from app.config import settings
from app.db import Base, engine, get_db
from app.models import Client, Conversation, Message, Order
from app.bot_engine import get_bot_response
from app.whatsapp_client import send_whatsapp_message

Base.metadata.create_all(bind=engine)

app = FastAPI(title="WhatsApp Order Bot")


@app.get("/webhook")
def verify_webhook(request: Request):
    """Unused with WAWP — it registers webhooks via its own API
    (POST https://api.wawp.net/v2/webhook/set) rather than the Meta-style
    GET challenge. Kept for BSPs that do use that verification style."""
    params = request.query_params
    if params.get("hub.verify_token") == settings.wa_verify_token:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    return Response(status_code=403)


@app.post("/webhook")
async def receive_message(request: Request, db: Session = Depends(get_db)):
    payload = await request.json()

    try:
        if payload["event"] != "message":
            # Other event types (message.ack, presence.update, etc) — ignore.
            return {"status": "ignored"}
        message = payload["payload"]
        if message.get("fromMe"):
            # Echo of a message this bot itself sent — ignore, or we'd loop.
            return {"status": "ignored"}
        if message.get("hasMedia") or not message.get("body"):
            # Only plain text is handled for now (images, voice notes, etc. skipped).
            return {"status": "ignored"}
        instance_id = payload["metadata"]["instance_id"]
        # `from` can be a privacy @lid address that WAWP's send API rejects
        # outright ("invalid_chat_id" — it wants a real phone number). The
        # real number lives at _data.Info.SenderAlt (e.g. "...@s.whatsapp.net",
        # sometimes with a ":<device_id>" suffix for multi-device accounts —
        # strip both) when WhatsApp exposes it; fall back to `from` otherwise.
        sender_alt = message.get("_data", {}).get("Info", {}).get("SenderAlt", "")
        customer_phone = sender_alt.split("@")[0].split(":")[0] if sender_alt else message["from"]
        # WhatsApp profile display name — customer-set, unverified, but useful
        # context for the owner ("New order from Ramesh (977...)" beats a bare number).
        customer_name = message.get("_data", {}).get("Info", {}).get("PushName", "")
        text = message["body"]
    except (KeyError, IndexError):
        return {"status": "ignored"}

    client = db.query(Client).filter_by(wa_phone_number_id=instance_id).first()
    if not client:
        print(f"[webhook] No client configured for instance_id={instance_id}")
        return {"status": "no_client"}

    # One ongoing thread per customer, regardless of `status` — a customer can
    # place any number of orders in the same conversation. `status` is kept as
    # an informational label only (has this customer ever ordered?), never as
    # a gate on which history the bot can see.
    conversation = (
        db.query(Conversation)
        .filter_by(client_id=client.id, customer_phone=customer_phone)
        .order_by(Conversation.id.desc())
        .first()
    )
    if not conversation:
        conversation = Conversation(
            client_id=client.id, customer_phone=customer_phone, customer_name=customer_name
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
    elif customer_name and conversation.customer_name != customer_name:
        # Profile names can change between messages — keep it current.
        conversation.customer_name = customer_name
        db.commit()

    history = conversation.messages

    result = get_bot_response(client, history, text)

    db.add(Message(conversation_id=conversation.id, role="user", content=text))
    db.add(Message(conversation_id=conversation.id, role="assistant", content=result.reply_text))
    db.commit()

    send_whatsapp_message(instance_id, customer_phone, result.reply_text)

    customer_label = (
        f"{conversation.customer_name} ({customer_phone})" if conversation.customer_name else customer_phone
    )

    if result.order_summary:
        order = Order(
            client_id=client.id,
            conversation_id=conversation.id,
            customer_phone=customer_phone,
            customer_name=conversation.customer_name,
            summary=result.order_summary,
        )
        db.add(order)
        conversation.status = "order_placed"
        db.commit()

        notify_text = f"New order from {customer_label}:\n{result.order_summary}"
        send_whatsapp_message(instance_id, client.owner_notify_number, notify_text)

    elif result.order_cancelled:
        last_order = (
            db.query(Order)
            .filter_by(conversation_id=conversation.id, status="confirmed")
            .order_by(Order.id.desc())
            .first()
        )
        if last_order:
            last_order.status = "cancelled"
            db.commit()
            notify_text = f"Order CANCELLED by {customer_label}:\n{last_order.summary}"
            send_whatsapp_message(instance_id, client.owner_notify_number, notify_text)

    return {"status": "ok"}
