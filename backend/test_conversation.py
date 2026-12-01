"""
Test the bot engine directly, without any WhatsApp/BSP setup.
Only requires ANTHROPIC_API_KEY in your .env file.

Usage: python test_conversation.py
"""

from app.db import Base, engine, run_migrations, SessionLocal
from app.models import Client, Conversation, Message
from app.bot_engine import get_bot_response

Base.metadata.create_all(bind=engine)
run_migrations()
db = SessionLocal()

client = db.query(Client).first()
if not client:
    print("Run `python seed_client.py` first.")
    raise SystemExit(1)

conversation = Conversation(client_id=client.id, customer_phone="9779811111111")
db.add(conversation)
db.commit()
db.refresh(conversation)

print(f"Chatting as a customer with: {client.name}\nType 'quit' to stop.\n")

while True:
    user_input = input("You: ")
    if user_input.lower() in ("quit", "exit"):
        break

    history = conversation.messages
    result = get_bot_response(client, history, user_input)

    db.add(Message(conversation_id=conversation.id, role="user", content=user_input))
    db.add(Message(conversation_id=conversation.id, role="assistant", content=result.reply_text))
    db.commit()

    print(f"Bot: {result.reply_text}")

    if result.order_summary:
        print(f"\n>>> ORDER CONFIRMED: {result.order_summary}")
        print(f">>> Would notify owner at {client.owner_notify_number}\n")
        conversation.status = "order_placed"
        db.commit()
        break

db.close()
