import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.db import Base


class WawpAccount(Base):
    """One row per WAWP account you've signed up for. Each WAWP account
    supports a limited number of WhatsApp instances (3 on the current plan)
    — this table is the pool the dashboard assigns new clients' instances
    from, and what makes "which access_token do I send this client's
    messages with" a lookup instead of a single global .env value."""

    __tablename__ = "wawp_accounts"

    id = Column(Integer, primary_key=True)
    label = Column(String, nullable=False)  # e.g. "wawp-account-1", for humans picking in the dashboard
    access_token = Column(String, nullable=False)
    instance_limit = Column(Integer, default=3)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    clients = relationship("Client", back_populates="wawp_account")


class Client(Base):
    """One row per business using the bot. This is what makes the bot
    'per-client customizable' without needing separate code per client."""

    __tablename__ = "clients"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    # Which WAWP account (and therefore which access_token) this client's
    # instance belongs to. Nullable so a client can exist before its real
    # WhatsApp instance is provisioned (e.g. testing via test_conversation.py).
    wawp_account_id = Column(Integer, ForeignKey("wawp_accounts.id"), nullable=True)
    # The WhatsApp phone_number_id that incoming webhooks reference.
    # This is how one webhook endpoint routes messages to the right client.
    wa_phone_number_id = Column(String, unique=True, nullable=False)
    # The number the business owner wants order notifications sent to.
    owner_notify_number = Column(String, nullable=False)
    # Free-text description of products/services, tone, and any rules the
    # bot should follow for this client. This is the "customization" layer.
    business_context = Column(Text, nullable=False, default="")

    # --- WhatsApp Cloud API cost controls (see app/whatsapp_policy.py) ---
    # Meta gives each business phone number 1,000 free *service* messages a
    # month (free-form replies inside the 24h customer service window);
    # from the 1,001st they're billed. Defaulting the cap to the free tier
    # means a client can never be billed for service replies unless an
    # admin deliberately raises it. 0 = block all, -1 = unlimited.
    wa_monthly_service_limit = Column(Integer, default=1000)
    # Template messages are the only thing that can be sent OUTSIDE the 24h
    # window (business-initiated), and every delivered template is billed.
    # Off by default — an admin opts a client in by raising this.
    wa_monthly_template_limit = Column(Integer, default=0)
    # Optional approved utility template used to alert the owner about new
    # orders when the owner hasn't messaged the business number in the last
    # 24h (free-form alerts are impossible outside that window). Expected
    # body: 2 variables -> {{1}} customer, {{2}} order summary.
    wa_owner_alert_template = Column(String, nullable=True)
    wa_template_language = Column(String, default="en")
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    wawp_account = relationship("WawpAccount", back_populates="clients")
    conversations = relationship("Conversation", back_populates="client")
    knowledge_sources = relationship("KnowledgeSource", back_populates="client")
    channels = relationship("Channel", back_populates="client")
    users = relationship("User", back_populates="client")


class User(Base):
    """A person who logs into the portal — a business owner or one of their
    agents. Replaces the single shared /admin Basic Auth login for anyone
    using the Next.js frontend. `client_id` is null for a platform
    superadmin (can see every business); set to one Client for an
    owner/agent scoped to just that business."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    name = Column(String, nullable=False)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True)
    role = Column(String, default="owner")  # owner | agent
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    client = relationship("Client", back_populates="users")
    assigned_conversations = relationship("Conversation", back_populates="assigned_user")


class Channel(Base):
    """One connected messaging channel for a client business. `external_id`
    is the WAWP instance_id (whatsapp — admin-provisioned, see
    app/whatsapp_client.py), the Facebook Page id (messenger), the
    Instagram-scoped user id (instagram — connected via standalone
    Instagram Login, a separate OAuth flow from messenger's Facebook Login
    for Business), or the Cloud API phone_number_id (whatsapp_cloud —
    self-serve via Embedded Signup, a second/independent way to connect
    WhatsApp; see app/meta_client.py and app/whatsapp_cloud_client.py)."""

    __tablename__ = "channels"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    type = Column(String, nullable=False)  # whatsapp | instagram | messenger | whatsapp_cloud
    external_id = Column(String, nullable=False)
    # Access token for messenger (Facebook Page token, doesn't expire),
    # instagram, or whatsapp_cloud (both Instagram-native and WhatsApp
    # Cloud API long-lived tokens DO expire — see token_expires_at). Null
    # for (WAWP-based) whatsapp channels, which resolve their token via
    # client.wawp_account instead. Not a pooled account like WawpAccount
    # because each connection has its own independent token from its own
    # OAuth grant.
    access_token = Column(String, nullable=True)
    # Set for instagram and whatsapp_cloud channels (~60 days out from
    # connecting/last refresh). Kept alive indefinitely by main.py's
    # background job — see _refresh_expiring_tokens. Messenger's Page
    # tokens don't expire, so this stays null there.
    token_expires_at = Column(DateTime, nullable=True)
    # whatsapp_cloud only: the 6-digit PIN generated at connect time and
    # sent with the phone number's /register call. Meta requires the same
    # PIN again for any future re-registration (e.g. after a migration),
    # so it has to be kept, not just used once and discarded.
    pin = Column(String, nullable=True)
    # Human-friendly label for channels whose external_id is an opaque
    # numeric ID (whatsapp_cloud's phone_number_id, mainly) — e.g. the
    # actual phone number, so the dashboard doesn't just show digits.
    display_name = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    client = relationship("Client", back_populates="channels")
    conversations = relationship("Conversation", back_populates="channel")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    # Nullable only for rows created before Channel existed (backfilled by
    # run_migrations()); every new conversation gets one going forward, and
    # a customer talking to the same business on two different channels
    # (WhatsApp and Instagram, say) is two separate conversations, not one.
    channel_id = Column(Integer, ForeignKey("channels.id"), nullable=True)
    customer_phone = Column(String, nullable=False)
    # WhatsApp profile display name (the customer's own "PushName") — not
    # verified or unique, just what they've set their profile name to.
    customer_name = Column(String, nullable=True)
    status = Column(String, default="active")  # active | order_placed
    # Who's expected to reply next. "ai" (default) means bot_engine handles
    # it automatically; "human" means a specific agent owns this thread and
    # AI stays quiet until it's handed back. See main.py's assign endpoint.
    assignee_type = Column(String, default="ai")  # ai | human
    assigned_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    # When the customer last messaged us. Meta channels (WhatsApp Cloud,
    # Messenger, Instagram) only allow free-form replies within 24h of
    # this — see app/whatsapp_policy.py.
    last_customer_message_at = Column(DateTime, nullable=True)
    # Set when the bot handed the thread to the team via request_human
    # ("Complaint: wrong size"), so the inbox can say WHY it needs a person.
    # Cleared once a human replies or hands it back to AI.
    attention_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    client = relationship("Client", back_populates="conversations")
    channel = relationship("Channel", back_populates="conversations")
    assigned_user = relationship("User", back_populates="assigned_conversations")
    messages = relationship("Message", back_populates="conversation", order_by="Message.id")


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    role = Column(String, nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    conversation = relationship("Conversation", back_populates="messages")


class KnowledgeSource(Base):
    """One row per document a client has uploaded for the RAG knowledge base
    (menu/price list, FAQ, policy doc, etc). The actual chunks + embeddings
    live in Chroma (app/knowledge_base.py) — this row just tracks what was
    uploaded and whether indexing succeeded, so re-uploads and failures are
    visible instead of silently overwriting Chroma data."""

    __tablename__ = "knowledge_sources"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    filename = Column(String, nullable=False)
    file_type = Column(String, nullable=False)  # xlsx | csv | docx | pdf | txt
    chunk_count = Column(Integer, default=0)
    status = Column(String, default="processing")  # processing | indexed | failed
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    client = relationship("Client", back_populates="knowledge_sources")


ORDER_STATUSES = ("confirmed", "dispatched", "delivered", "refused", "returned", "cancelled")


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    # The channel identity of the customer (WhatsApp number, Messenger PSID,
    # Instagram id) — NOT necessarily a callable phone number.
    customer_phone = Column(String, nullable=False)
    customer_name = Column(String, nullable=True)
    summary = Column(Text, nullable=False)
    # Structured fields filled from the bot's finalize_order tool call.
    # items_json: [{"name", "variant", "quantity", "unit_price"}]
    items_json = Column(Text, nullable=True)
    delivery_phone = Column(String, nullable=True)  # number the courier calls
    delivery_address = Column(Text, nullable=True)
    payment_method = Column(String, nullable=True)  # cod | prepaid
    delivery_charge = Column(Float, nullable=True)
    total = Column(Float, nullable=True)
    # confirmed -> dispatched -> delivered | refused | returned; or cancelled
    status = Column(String, default="confirmed")
    # Null = the business hasn't looked at it yet ("New" badge + nav count).
    seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    conversation = relationship("Conversation")


LEAD_STATUSES = ("new", "contacted", "converted", "lost")
OPEN_LEAD_STATUSES = ("new", "contacted")


class Lead(Base):
    """A customer who showed real buying interest without ordering yet
    (bulk quote, callback, restock, "I'll decide later"), captured by the
    bot's capture_lead tool so the owner can follow up instead of the
    interest getting lost in chat history. At most one OPEN lead per
    conversation — a repeat signal updates it rather than piling up rows —
    and it's marked converted automatically when that chat places an order."""

    __tablename__ = "leads"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    customer_phone = Column(String, nullable=False)  # channel identity, like Order.customer_phone
    customer_name = Column(String, nullable=True)
    interest = Column(Text, nullable=False)
    contact_phone = Column(String, nullable=True)
    notes = Column(Text, nullable=True)  # the business's own follow-up notes
    status = Column(String, default="new")  # new | contacted | converted | lost
    seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    conversation = relationship("Conversation")


class WhatsAppMessageLog(Base):
    """Every WhatsApp Cloud API message we receive or send, for two jobs:
    1. De-duplicating Meta's webhook retries (inbound `wamid` is unique —
       Meta re-delivers a webhook if we're slow to answer, which would
       otherwise make the bot reply twice).
    2. Counting outbound service/template messages per client per month
       against the limits on Client, and recording what Meta itself
       reported as billable (from `statuses[].pricing` webhooks)."""

    __tablename__ = "whatsapp_message_log"

    id = Column(Integer, primary_key=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    channel_id = Column(Integer, ForeignKey("channels.id"), nullable=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=True)
    wamid = Column(String, unique=True, nullable=True)
    direction = Column(String, nullable=False)  # inbound | outbound
    kind = Column(String, nullable=True)  # service | template (outbound only)
    template_name = Column(String, nullable=True)
    # From Meta's status webhook — null until Meta reports it.
    pricing_category = Column(String, nullable=True)  # service | utility | marketing | authentication
    billable = Column(Boolean, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)
