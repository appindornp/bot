import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.db import Base


class Client(Base):
    """One row per business using the bot. This is what makes the bot
    'per-client customizable' without needing separate code per client."""

    __tablename__ = "clients"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    # The WhatsApp phone_number_id that incoming webhooks reference.
    # This is how one webhook endpoint routes messages to the right client.
    wa_phone_number_id = Column(String, unique=True, nullable=False)
    # The number the business owner wants order notifications sent to.
    owner_notify_number = Column(String, nullable=False)
    # Free-text description of products/services, tone, and any rules the
    # bot should follow for this client. This is the "customization" layer.
    business_context = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    conversations = relationship("Conversation", back_populates="client")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    customer_phone = Column(String, nullable=False)
    # WhatsApp profile display name (the customer's own "PushName") — not
    # verified or unique, just what they've set their profile name to.
    customer_name = Column(String, nullable=True)
    status = Column(String, default="active")  # active | order_placed
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    client = relationship("Client", back_populates="conversations")
    messages = relationship("Message", back_populates="conversation", order_by="Message.id")


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    role = Column(String, nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    conversation = relationship("Conversation", back_populates="messages")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    customer_phone = Column(String, nullable=False)
    customer_name = Column(String, nullable=True)
    summary = Column(Text, nullable=False)
    status = Column(String, default="confirmed")  # confirmed | cancelled
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
