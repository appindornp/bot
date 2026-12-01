import asyncio
import datetime
import json
import re
import secrets
import uuid

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import func, text as sql_text
from sqlalchemy.orm import Session

from app.auth import create_access_token, create_oauth_state_token, get_current_user, hash_password, verify_oauth_state_token, verify_password
from app.config import check_production_settings, settings
from app.db import Base, SessionLocal, engine, get_db, run_migrations
from app.ingestion_service import ingest_file
from app.knowledge_base import delete_source_chunks
from app.meta_client import (
    exchange_code_for_token,
    exchange_instagram_code_for_token,
    get_facebook_oauth_redirect_url,
    get_instagram_account_info,
    get_instagram_long_lived_token,
    get_instagram_oauth_redirect_url,
    get_instagram_participant_name,
    get_long_lived_user_token,
    get_messenger_participant_name,
    get_page_name,
    list_pages,
    refresh_instagram_token,
    subscribe_instagram_webhook,
    send_facebook_message,
    send_instagram_message,
    subscribe_page_to_webhook,
)
from app.models import (
    LEAD_STATUSES,
    OPEN_LEAD_STATUSES,
    ORDER_STATUSES,
    Channel,
    Client,
    Conversation,
    KnowledgeSource,
    Lead,
    Message,
    Order,
    User,
    WawpAccount,
)
from app.bot_engine import BotResult, get_bot_response
from app.vision import describe_image, photo_message_text
from app.voice import transcribe_audio
from app.whatsapp_client import download_media, send_whatsapp_message
from app.whatsapp_cloud_client import (
    download_whatsapp_media,
    exchange_code_for_token as exchange_whatsapp_code_for_token,
    generate_registration_pin,
    get_long_lived_whatsapp_token,
    get_phone_number_display_info,
    register_phone_number,
    get_waba_phone_number_ids,
    send_whatsapp_cloud_message,
    send_whatsapp_cloud_template,
    subscribe_waba_to_webhook,
)
from app.whatsapp_policy import (
    apply_status_update,
    check_service_send,
    check_template_send,
    is_window_open,
    monthly_usage,
    record_inbound,
    record_outbound,
    window_expires_at,
)

check_production_settings()
Base.metadata.create_all(bind=engine)
run_migrations()

app = FastAPI(title="WhatsApp Order Bot")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
templates = Jinja2Templates(directory="app/templates")


# --- Token refresh (Instagram + WhatsApp Cloud) ---------------------------
# Facebook Page tokens (Messenger) never expire on their own, so they need
# no equivalent of this. Instagram and WhatsApp Cloud API tokens both DO —
# ~60 days — and without something renewing them proactively, a connected
# business would silently stop receiving messages the day one lapses, with
# no obvious symptom pointing back to "the token expired." Refreshing well
# before that (a week of margin) keeps a connection alive indefinitely with
# the business never having to notice or reconnect. Meta requires a token
# be at least 24h old before it can be refreshed, so this only acts on ones
# actually approaching expiry.
TOKEN_REFRESH_MARGIN = datetime.timedelta(days=7)
TOKEN_REFRESH_INTERVAL = datetime.timedelta(hours=12)

# type -> the refresh_*(token) -> (new_token, expires_in_seconds) function
# for that channel type. Both happen to share the same "exchange the
# current token for a fresh one" shape even though they're unrelated APIs.
_TOKEN_REFRESHERS = {
    "instagram": refresh_instagram_token,
    "whatsapp_cloud": get_long_lived_whatsapp_token,
}


_TOKEN_IN_TEXT_RE = re.compile(r"(access_token|fb_exchange_token|client_secret|code)=[^&\s'\"]+")


def _redact(text: str) -> str:
    """httpx errors include the full request URL, which for Meta's token
    endpoints carries the token itself; keep those out of the logs."""
    return _TOKEN_IN_TEXT_RE.sub(lambda m: m.group(1) + "=***", text)


def _refresh_expiring_tokens() -> None:
    db = SessionLocal()
    try:
        cutoff = datetime.datetime.utcnow() + TOKEN_REFRESH_MARGIN
        expiring = (
            db.query(Channel)
            .filter(Channel.type.in_(_TOKEN_REFRESHERS.keys()), Channel.token_expires_at.isnot(None), Channel.token_expires_at < cutoff)
            .all()
        )
        for channel in expiring:
            try:
                refresher = _TOKEN_REFRESHERS[channel.type]
                new_token, expires_in = refresher(channel.access_token)
                channel.access_token = new_token
                channel.token_expires_at = datetime.datetime.utcnow() + datetime.timedelta(seconds=expires_in)
                db.commit()
                print(f"[token_refresh] Renewed {channel.type} token for channel {channel.id} ({channel.external_id})")
            except Exception as e:
                db.rollback()
                # Don't let one client's failed refresh (e.g. they revoked
                # access on Meta's side) stop the others in this batch, or
                # skip future cycles for everyone else.
                print(f"[token_refresh] Failed for channel {channel.id} ({channel.type}, {channel.external_id}): {_redact(str(e))}")
    finally:
        db.close()


async def _token_refresh_loop() -> None:
    while True:
        try:
            _refresh_expiring_tokens()
        except Exception as e:
            print(f"[token_refresh] Batch failed: {e}")
        await asyncio.sleep(TOKEN_REFRESH_INTERVAL.total_seconds())


@app.on_event("startup")
async def _start_token_refresh_loop() -> None:
    asyncio.create_task(_token_refresh_loop())


def require_admin(x_admin_key: str = Header(default="")) -> None:
    if x_admin_key != settings.admin_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Key header")


_basic_auth = HTTPBasic()


def require_admin_basic(credentials: HTTPBasicCredentials = Depends(_basic_auth)) -> None:
    valid = secrets.compare_digest(credentials.username, "admin") and secrets.compare_digest(
        credentials.password, settings.admin_api_key
    )
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid credentials", headers={"WWW-Authenticate": "Basic"})


# --- Shared order helpers (all channels) ------------------------------------


def _num(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _save_order(db: Session, client: Client, conversation: Conversation, customer_id: str, result: BotResult) -> Order:
    """Turns a finalize_order tool call into an Order row. Structured fields
    are best-effort: whatever the model filled in is kept, the rest stays
    NULL — the plain-text summary is always there as the fallback."""
    details = result.order_details or {}
    items = details.get("items") if isinstance(details.get("items"), list) else None
    payment = (details.get("payment_method") or "").lower() or None
    order = Order(
        client_id=client.id,
        conversation_id=conversation.id,
        customer_phone=customer_id,
        customer_name=details.get("customer_name") or conversation.customer_name,
        summary=result.order_summary,
        items_json=json.dumps(items, ensure_ascii=False) if items else None,
        delivery_phone=details.get("delivery_phone") or None,
        delivery_address=details.get("delivery_address") or None,
        payment_method=payment if payment in ("cod", "prepaid") else None,
        delivery_charge=_num(details.get("delivery_charge")),
        total=_num(details.get("total")),
    )
    db.add(order)
    conversation.status = "order_placed"
    # The interest this chat showed earlier turned into a sale.
    db.query(Lead).filter(
        Lead.conversation_id == conversation.id, Lead.status.in_(OPEN_LEAD_STATUSES)
    ).update({"status": "converted"}, synchronize_session=False)
    db.commit()
    db.refresh(order)
    return order


def _apply_lead_and_handoff(db: Session, conversation: Conversation, customer_id: str, result: BotResult) -> list[str]:
    """Records capture_lead / request_human outcomes from this bot turn and
    returns owner-alert texts for them (each webhook pushes those over its
    own channel, same as order alerts)."""
    alerts: list[str] = []
    label = f"{conversation.customer_name} ({customer_id})" if conversation.customer_name else customer_id

    if result.lead and not result.order_summary:
        interest = (result.lead.get("interest") or "").strip()
        if interest:
            name = (result.lead.get("customer_name") or "").strip() or conversation.customer_name
            phone = (result.lead.get("contact_phone") or "").strip() or None
            lead = (
                db.query(Lead)
                .filter(Lead.conversation_id == conversation.id, Lead.status.in_(OPEN_LEAD_STATUSES))
                .order_by(Lead.id.desc())
                .first()
            )
            if lead:
                # Same open interest getting more specific: update, don't duplicate.
                lead.interest = interest
                lead.customer_name = name or lead.customer_name
                lead.contact_phone = phone or lead.contact_phone
                lead.seen_at = None  # resurface it: there's new information
            else:
                db.add(Lead(
                    client_id=conversation.client_id, conversation_id=conversation.id, customer_phone=customer_id,
                    customer_name=name, interest=interest, contact_phone=phone,
                ))
                alerts.append(f"New lead from {label}:\n{interest}" + (f"\nPhone: {phone}" if phone else ""))
            db.commit()

    if result.human_request:
        conversation.assignee_type = "human"
        conversation.assigned_user_id = None
        conversation.attention_reason = result.human_request
        db.commit()
        alerts.append(f"{label} needs a person (AI paused in this chat):\n{result.human_request}")

    return alerts


def _customer_refusal_count(db: Session, client_id: int, customer_phone: str) -> int:
    """COD orders this same customer refused/returned with THIS business
    before — scoped to one seller's own history on purpose (no shared
    cross-seller blacklist: that's a privacy/legal problem)."""
    return (
        db.query(Order)
        .filter(Order.client_id == client_id, Order.customer_phone == customer_phone, Order.status.in_(("refused", "returned")))
        .count()
    )


def _order_alert_text(db: Session, order: Order, customer_label: str) -> str:
    lines = [f"New order #{order.id} from {customer_label}:", order.summary]
    if order.delivery_address:
        lines.append(f"Address: {order.delivery_address}")
    if order.delivery_phone:
        lines.append(f"Phone: {order.delivery_phone}")
    if order.total is not None:
        lines.append(f"Total: Rs {order.total:g} ({(order.payment_method or 'cod').upper()})")
    refusals = _customer_refusal_count(db, order.client_id, order.customer_phone)
    if refusals:
        lines.append(f"WARNING: this customer refused/returned {refusals} earlier order(s) — confirm before dispatch.")
    return "\n".join(lines)


def _channel_type(conversation: Conversation | None) -> str:
    return conversation.channel.type if conversation and conversation.channel else "whatsapp"


def _lead_to_dict(lead: Lead) -> dict:
    return {
        "id": lead.id,
        "conversation_id": lead.conversation_id,
        "customer_phone": lead.customer_phone,
        "customer_name": lead.customer_name,
        "interest": lead.interest,
        "contact_phone": lead.contact_phone,
        "notes": lead.notes,
        "status": lead.status,
        "channel_type": _channel_type(lead.conversation),
        "seen": lead.seen_at is not None,
        "created_at": lead.created_at,
        "updated_at": lead.updated_at,
    }


def _order_to_dict(db: Session, order: Order) -> dict:
    return {
        "id": order.id,
        "conversation_id": order.conversation_id,
        "customer_phone": order.customer_phone,
        "customer_name": order.customer_name,
        "summary": order.summary,
        "items": json.loads(order.items_json) if order.items_json else [],
        "delivery_phone": order.delivery_phone,
        "delivery_address": order.delivery_address,
        "payment_method": order.payment_method,
        "delivery_charge": order.delivery_charge,
        "total": order.total,
        "status": order.status,
        "customer_refusal_count": _customer_refusal_count(db, order.client_id, order.customer_phone),
        "channel_type": _channel_type(order.conversation),
        "seen": order.seen_at is not None,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
    }


def _describe_photo_or_none(image_bytes: bytes, mime_type: str, caption: str | None) -> str | None:
    try:
        return photo_message_text(describe_image(image_bytes, mime_type), caption)
    except Exception as e:
        print(f"[vision] Could not describe photo: {e}")
        return None


@app.get("/health")
def health(db: Session = Depends(get_db)):
    """Railway's deploy health check: the app is up AND the database answers."""
    db.execute(sql_text("SELECT 1"))
    return {"status": "ok"}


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

        # WAHA's documented media shape: {"hasMedia": true, "media": {"url", "mimetype", ...}}.
        # Unverified against a real WAWP voice note yet — if voice_media_url ends up
        # None below despite hasMedia being true, log the raw `message` dict to see
        # what the actual field names are and fix the extraction here.
        media = message.get("media") or {}
        mimetype = media.get("mimetype", "") or ""
        voice_media_url = media.get("url") if message.get("hasMedia") and mimetype.startswith("audio/") else None
        image_media_url = media.get("url") if message.get("hasMedia") and mimetype.startswith("image/") else None
        if message.get("hasMedia") and not voice_media_url and not image_media_url:
            # Video, documents, or media whose URL we couldn't find — not handled.
            return {"status": "ignored"}
        text = message.get("body") if not voice_media_url and not image_media_url else None
        if not voice_media_url and not image_media_url and not text:
            return {"status": "ignored"}
    except (KeyError, IndexError):
        return {"status": "ignored"}

    channel = db.query(Channel).filter_by(type="whatsapp", external_id=instance_id).first()
    client = channel.client if channel else None
    if not client:
        print(f"[webhook] No client configured for instance_id={instance_id}")
        return {"status": "no_client"}
    if not client.wawp_account:
        # Onboarded in the dashboard but not yet assigned a WAWP account —
        # can't send a reply without an access_token, so don't try.
        print(f"[webhook] Client {client.name!r} has no WAWP account assigned, cannot reply")
        return {"status": "no_wawp_account"}
    access_token = client.wawp_account.access_token

    if voice_media_url:
        try:
            text = transcribe_audio(download_media(voice_media_url))
            if not text:
                raise ValueError("empty transcription")
        except Exception as e:
            print(f"[webhook] Voice note transcription failed: {e}")
            send_whatsapp_message(
                access_token, instance_id, customer_phone,
                "Sorry, I couldn't quite make out that voice message — could you type it instead?",
            )
            return {"status": "transcription_failed"}

    if image_media_url:
        text = None
        try:
            text = _describe_photo_or_none(download_media(image_media_url), mimetype, message.get("body") or message.get("caption"))
        except Exception as e:
            print(f"[webhook] Image download failed: {e}")
        if not text:
            send_whatsapp_message(
                access_token, instance_id, customer_phone,
                "Sorry, I couldn't open that photo — could you tell me the product name or code?",
            )
            return {"status": "image_failed"}

    # One ongoing thread per customer per channel, regardless of `status` — a
    # customer can place any number of orders in the same conversation.
    # `status` is kept as an informational label only (has this customer
    # ever ordered?), never as a gate on which history the bot can see.
    conversation = (
        db.query(Conversation)
        .filter_by(channel_id=channel.id, customer_phone=customer_phone)
        .order_by(Conversation.id.desc())
        .first()
    )
    if not conversation:
        conversation = Conversation(
            client_id=client.id, channel_id=channel.id, customer_phone=customer_phone, customer_name=customer_name
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
    elif customer_name and conversation.customer_name != customer_name:
        # Profile names can change between messages — keep it current.
        conversation.customer_name = customer_name
        db.commit()

    db.add(Message(conversation_id=conversation.id, role="user", content=text))
    conversation.last_customer_message_at = datetime.datetime.utcnow()
    db.commit()

    if conversation.assignee_type == "human":
        # A human has claimed this thread — the bot stays quiet until it's
        # handed back to AI. (No inbox UI to reply from yet; the message is
        # stored and waiting once that exists.)
        return {"status": "awaiting_human"}

    # get_bot_response takes prior history and the new message separately,
    # so exclude the message just stored above (it's `text` again below).
    history = conversation.messages[:-1]

    result = get_bot_response(client, history, text)

    db.add(Message(conversation_id=conversation.id, role="assistant", content=result.reply_text))
    db.commit()

    send_whatsapp_message(access_token, instance_id, customer_phone, result.reply_text)

    customer_label = (
        f"{conversation.customer_name} ({customer_phone})" if conversation.customer_name else customer_phone
    )

    if result.order_summary:
        order = _save_order(db, client, conversation, customer_phone, result)
        notify_text = _order_alert_text(db, order, customer_label)
        send_whatsapp_message(access_token, instance_id, client.owner_notify_number, notify_text)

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
            send_whatsapp_message(access_token, instance_id, client.owner_notify_number, notify_text)

    for alert in _apply_lead_and_handoff(db, conversation, customer_phone, result):
        send_whatsapp_message(access_token, instance_id, client.owner_notify_number, alert)

    return {"status": "ok"}


# --- Portal auth (JWT, for the Next.js frontend) -----------------------------
# Replaces the single shared /admin Basic Auth login for anything a real
# business owner or agent logs into. Signup creates both a new Client
# (business) and its first User (owner) in one step.


class SignupRequest(BaseModel):
    business_name: str
    name: str
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@app.post("/api/auth/signup", response_model=TokenResponse)
def signup(body: SignupRequest, db: Session = Depends(get_db)):
    if db.query(User).filter_by(email=body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    # No WhatsApp instance yet at signup time — wa_phone_number_id can't be
    # null (webhook routing depends on it being unique/set), so it gets a
    # placeholder until the business connects a real channel from the
    # dashboard, same as how wawp_account_id already starts out unset.
    client = Client(
        name=body.business_name,
        wa_phone_number_id=f"pending-{uuid.uuid4().hex[:12]}",
        owner_notify_number="",
        business_context="",
    )
    db.add(client)
    db.commit()
    db.refresh(client)

    user = User(email=body.email, password_hash=hash_password(body.password), name=body.name, client_id=client.id, role="owner")
    db.add(user)
    db.commit()
    db.refresh(user)

    return TokenResponse(access_token=create_access_token(user.id))


@app.post("/api/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=body.email).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return TokenResponse(access_token=create_access_token(user.id))


@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "client_id": user.client_id,
        "client_name": user.client.name if user.client else None,
    }


# --- Facebook Messenger + Instagram: connect flows + webhook ---------------
# Two separate OAuth flows (see app/meta_client.py's module docstring for
# why) that converge on the same webhook. Both connect endpoints are meant
# to be opened in a popup window, not a full-page redirect — the callback
# below replies with a tiny HTML page that posts the result back to
# `window.opener` and closes itself, rather than navigating anywhere.
# Untested against a live Meta App (none existed yet when this was
# written); verify each step against real traffic before relying on it.


def _oauth_popup_response(success: bool, connected: int = 0, error: str = "") -> HTMLResponse:
    message = {"source": "oauth_popup", "success": success, "connected": connected, "error": error}
    body_text = f"Connected {connected} channel(s). You can close this window." if success else f"Connection failed: {error}"
    html = f"""<!doctype html>
<html><body style="font-family: sans-serif; padding: 2rem;">
<p>{body_text}</p>
<script>
  if (window.opener) {{
    window.opener.postMessage({json.dumps(message)}, {json.dumps(settings.frontend_base_url)});
  }}
  window.close();
</script>
</body></html>"""
    return HTMLResponse(content=html)


@app.get("/api/meta/oauth/start")
def meta_oauth_start(user: User = Depends(get_current_user)):
    if not user.client_id:
        raise HTTPException(status_code=400, detail="This account isn't associated with a business yet")
    state = create_oauth_state_token(user.client_id)
    return {"redirect_url": get_facebook_oauth_redirect_url(state)}


@app.get("/api/meta/oauth/callback")
def meta_oauth_callback(code: str, state: str, db: Session = Depends(get_db)):
    try:
        client_id = verify_oauth_state_token(state)
        client = db.query(Client).filter_by(id=client_id).first()
        if not client:
            raise HTTPException(status_code=404, detail="Client not found")

        short_lived_token = exchange_code_for_token(code)
        long_lived_token = get_long_lived_user_token(short_lived_token)
        pages = list_pages(long_lived_token)

        for page in pages:
            messenger_channel = db.query(Channel).filter_by(type="messenger", external_id=page["id"]).first()
            if messenger_channel:
                messenger_channel.access_token = page["access_token"]
                messenger_channel.display_name = page.get("name") or messenger_channel.display_name
            else:
                db.add(Channel(
                    client_id=client.id, type="messenger", external_id=page["id"],
                    access_token=page["access_token"], display_name=page.get("name"),
                ))
            subscribe_page_to_webhook(page["id"], page["access_token"])
        db.commit()
        return _oauth_popup_response(success=True, connected=len(pages))
    except HTTPException as e:
        return _oauth_popup_response(success=False, error=str(e.detail))
    except Exception as e:
        print(f"[meta_oauth_callback] failed: {e}")
        return _oauth_popup_response(success=False, error="Connection failed, please try again")


@app.get("/api/instagram/oauth/start")
def instagram_oauth_start(user: User = Depends(get_current_user)):
    if not user.client_id:
        raise HTTPException(status_code=400, detail="This account isn't associated with a business yet")
    state = create_oauth_state_token(user.client_id)
    return {"redirect_url": get_instagram_oauth_redirect_url(state)}


@app.get("/api/instagram/oauth/callback")
def instagram_oauth_callback(code: str, state: str, db: Session = Depends(get_db)):
    try:
        client_id = verify_oauth_state_token(state)
        client = db.query(Client).filter_by(id=client_id).first()
        if not client:
            raise HTTPException(status_code=404, detail="Client not found")

        short_lived_token, ig_user_id = exchange_instagram_code_for_token(code)
        long_lived_token, expires_in = get_instagram_long_lived_token(short_lived_token)
        account = get_instagram_account_info(long_lived_token)
        expires_at = datetime.datetime.utcnow() + datetime.timedelta(seconds=expires_in)

        channel = db.query(Channel).filter_by(type="instagram", external_id=account["id"]).first()
        if channel:
            channel.access_token = long_lived_token
            channel.token_expires_at = expires_at
            channel.display_name = account.get("username") or channel.display_name
        else:
            db.add(Channel(
                client_id=client.id, type="instagram", external_id=account["id"],
                access_token=long_lived_token, token_expires_at=expires_at,
                display_name=account.get("username") or None,
            ))
        db.commit()

        try:
            subscribe_instagram_webhook(account["id"], long_lived_token)
        except Exception as e:
            # Don't fail the whole connect over this — the channel/token are
            # already stored, which is the more important half. Logged so
            # it's visible if this turns out to be why messages aren't
            # arriving (see backend/README.md's Instagram section).
            print(f"[instagram_oauth_callback] webhook subscription failed (channel still saved): {e}")

        return _oauth_popup_response(success=True, connected=1)
    except HTTPException as e:
        return _oauth_popup_response(success=False, error=str(e.detail))
    except Exception as e:
        print(f"[instagram_oauth_callback] failed: {e}")
        return _oauth_popup_response(success=False, error="Connection failed, please try again")


@app.get("/api/whatsapp/oauth/config")
def whatsapp_oauth_config(user: User = Depends(get_current_user)):
    """Embedded Signup runs entirely client-side via the Facebook JS SDK —
    there's no redirect URL for us to build server-side like Messenger/
    Instagram's *_oauth_redirect_url(). The frontend just needs our App ID
    and this signup configuration ID to call FB.login() itself."""
    if not user.client_id:
        raise HTTPException(status_code=400, detail="This account isn't associated with a business yet")
    if not settings.meta_whatsapp_config_id:
        raise HTTPException(status_code=503, detail="WhatsApp isn't configured on this server yet (missing META_WHATSAPP_CONFIG_ID)")
    return {
        "app_id": settings.meta_app_id,
        "config_id": settings.meta_whatsapp_config_id,
        "graph_api_version": settings.meta_graph_api_version,
    }


class WhatsAppConnectRequest(BaseModel):
    code: str
    waba_id: str
    phone_number_id: str | None = None
    # True when the business connected the number it already uses in the
    # WhatsApp Business app (Meta "coexistence"). Such numbers are already
    # live, so they must not be re-registered: that would log the phone's
    # Business app out of its own number.
    coexistence: bool = False


@app.post("/api/whatsapp/oauth/callback")
def whatsapp_oauth_callback(body: WhatsAppConnectRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.client_id:
        raise HTTPException(status_code=400, detail="This account isn't associated with a business yet")
    client = db.query(Client).filter_by(id=user.client_id).first()

    try:
        short_lived_token = exchange_whatsapp_code_for_token(body.code)
        long_lived_token, expires_in = get_long_lived_whatsapp_token(short_lived_token)
        expires_at = datetime.datetime.utcnow() + datetime.timedelta(seconds=expires_in)

        subscribe_waba_to_webhook(body.waba_id, long_lived_token)

        phone_number_id = body.phone_number_id
        if not phone_number_id:
            ids = get_waba_phone_number_ids(body.waba_id, long_lived_token)
            if not ids:
                raise HTTPException(status_code=400, detail="No phone number was found on that WhatsApp account.")
            phone_number_id = ids[0]

        pin = None
        if not body.coexistence:
            # Required once before a new number can send/receive anything
            # via the Cloud API. The PIN itself is arbitrary — Meta just
            # needs one on file for future two-step verification, not
            # something the business picks or ever sees.
            pin = generate_registration_pin()
            register_phone_number(phone_number_id, long_lived_token, pin)

        try:
            display_name = get_phone_number_display_info(phone_number_id, long_lived_token).get("display_phone_number")
        except Exception:
            display_name = None  # cosmetic only — connection still succeeds without it

        channel = db.query(Channel).filter_by(type="whatsapp_cloud", external_id=phone_number_id).first()
        if channel:
            channel.client_id = client.id
            channel.access_token = long_lived_token
            channel.token_expires_at = expires_at
            channel.pin = pin or channel.pin
            channel.display_name = display_name
        else:
            db.add(Channel(
                client_id=client.id, type="whatsapp_cloud", external_id=phone_number_id,
                access_token=long_lived_token, token_expires_at=expires_at, pin=pin, display_name=display_name,
            ))
        db.commit()
        return {"status": "ok", "display_name": display_name}
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=400, detail=f"Meta rejected the connection: {e.response.text}")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Connection failed: {e}")


@app.get("/api/channels")
def list_channels(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.client_id:
        return []
    channels = db.query(Channel).filter_by(client_id=user.client_id).order_by(Channel.id).all()
    return [
        {"id": c.id, "type": c.type, "external_id": c.external_id, "display_name": c.display_name, "created_at": c.created_at}
        for c in channels
    ]


@app.delete("/api/channels/{channel_id}")
def disconnect_channel(channel_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Only removes our stored record + token — it does not revoke anything
    # on Meta's side. Re-running the OAuth connect flow re-adds the same
    # row (matched by type + external_id, see meta_oauth_callback /
    # instagram_oauth_callback) with a fresh token, which is the "reconnect"
    # use case this exists for.
    channel = db.query(Channel).filter_by(id=channel_id, client_id=user.client_id).first()
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found")
    db.delete(channel)
    db.commit()
    return {"status": "disconnected"}


# --- Inbox: conversations + replying -----------------------------------
# The portal's main surface — reading and replying to customer messages
# across every connected channel. A human reply here (or an explicit
# takeover) sets assignee_type="human", which pauses bot_engine's automatic
# replies for that thread (see main.py's webhook handlers); handback
# resumes AI. Polling-based for now, per the earlier real-time-approach
# decision — the frontend re-fetches this on an interval rather than a
# websocket push.


def _send_via_channel(channel: Channel, client: Client, recipient: str, text: str) -> None:
    if channel.type == "whatsapp":
        if not client.wawp_account:
            raise HTTPException(status_code=400, detail="This client's WhatsApp account isn't fully configured")
        send_whatsapp_message(client.wawp_account.access_token, channel.external_id, recipient, text)
    elif channel.type == "messenger":
        send_facebook_message(channel.access_token, recipient, text)
    elif channel.type == "instagram":
        send_instagram_message(channel.access_token, recipient, text)
    elif channel.type == "whatsapp_cloud":
        send_whatsapp_cloud_message(channel.external_id, channel.access_token, recipient, text)
    else:
        raise HTTPException(status_code=400, detail=f"Don't know how to send on channel type {channel.type!r}")


def _get_owned_conversation(conversation_id: int, user: User, db: Session) -> Conversation:
    conversation = db.query(Conversation).filter_by(id=conversation_id, client_id=user.client_id).first()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


@app.get("/api/conversations")
def list_conversations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.client_id:
        return []
    conversations = (
        db.query(Conversation)
        .filter_by(client_id=user.client_id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )
    # One grouped query each instead of a lookup per conversation.
    open_orders = dict(
        db.query(Order.conversation_id, func.count(Order.id))
        .filter(Order.client_id == user.client_id, Order.status.in_(("confirmed", "dispatched")))
        .group_by(Order.conversation_id)
        .all()
    )
    open_lead_ids = {
        cid for (cid,) in db.query(Lead.conversation_id)
        .filter(Lead.client_id == user.client_id, Lead.status.in_(OPEN_LEAD_STATUSES))
        .distinct()
    }
    result = []
    for c in conversations:
        last_message = c.messages[-1] if c.messages else None
        result.append({
            "id": c.id,
            "channel_type": c.channel.type if c.channel else "whatsapp",
            "customer_name": c.customer_name,
            "customer_phone": c.customer_phone,
            "status": c.status,
            "assignee_type": c.assignee_type,
            "assigned_user_id": c.assigned_user_id,
            # For Meta channels: free-form replies only work while this is
            # true; after that only a (billed) template can reach them.
            "reply_window_open": is_window_open(c),
            "reply_window_expires_at": window_expires_at(c),
            "attention_reason": c.attention_reason,
            "open_order_count": open_orders.get(c.id, 0),
            "has_open_lead": c.id in open_lead_ids,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
            "last_message": (
                {"role": last_message.role, "content": last_message.content, "created_at": last_message.created_at}
                if last_message else None
            ),
        })
    return result


@app.get("/api/conversations/{conversation_id}/messages")
def get_conversation_messages(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    conversation = _get_owned_conversation(conversation_id, user, db)
    return [
        {"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at}
        for m in conversation.messages
    ]


@app.get("/api/conversations/{conversation_id}/orders")
def get_conversation_orders(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Backs the inbox's customer-profile panel — order history for just
    this thread, not the customer's whole cross-channel history (a phone
    number/PSID isn't guaranteed unique across channels)."""
    conversation = _get_owned_conversation(conversation_id, user, db)
    orders = (
        db.query(Order)
        .filter_by(conversation_id=conversation.id)
        .order_by(Order.id.desc())
        .all()
    )
    return [_order_to_dict(db, o) for o in orders]


class ReplyRequest(BaseModel):
    text: str


@app.post("/api/conversations/{conversation_id}/reply")
def reply_to_conversation(conversation_id: int, body: ReplyRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    conversation = _get_owned_conversation(conversation_id, user, db)
    if not conversation.channel:
        raise HTTPException(status_code=400, detail="This conversation has no channel to reply through")

    channel = conversation.channel
    if channel.type in ("whatsapp_cloud", "messenger", "instagram") and not is_window_open(conversation):
        # Meta rejects free-form messages after 24h of customer silence on
        # all three channels; on WhatsApp the only way back in is a template.
        raise HTTPException(
            status_code=409,
            detail="The 24-hour reply window has closed. "
            + ("Send an approved template message instead." if channel.type == "whatsapp_cloud"
               else "Wait for the customer to message again."),
        )
    if channel.type == "whatsapp_cloud":
        if not _send_cloud_service_message(db, conversation.client, channel, conversation, conversation.customer_phone, body.text):
            decision = check_service_send(db, conversation.client, conversation)
            raise HTTPException(status_code=409 if not decision.allowed else 502, detail=decision.reason or "WhatsApp rejected the message")
    else:
        _send_via_channel(channel, conversation.client, conversation.customer_phone, body.text)

    db.add(Message(conversation_id=conversation.id, role="assistant", content=body.text))
    # Replying manually implies taking ownership — AI stays quiet on this
    # thread from now on until handed back (see /handback below).
    conversation.assignee_type = "human"
    conversation.assigned_user_id = user.id
    conversation.attention_reason = None  # a person has answered
    db.commit()
    return {"status": "sent"}


class TemplateRequest(BaseModel):
    template_name: str
    language: str | None = None
    params: list[str] = []


@app.post("/api/conversations/{conversation_id}/template")
def send_template_to_conversation(
    conversation_id: int, body: TemplateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Business-initiated WhatsApp message (e.g. "your order is dispatched")
    — the only way to reach a customer outside the 24h window. Every
    delivered template is billed by Meta, so it's capped per client per
    month (Client.wa_monthly_template_limit, off by default)."""
    conversation = _get_owned_conversation(conversation_id, user, db)
    channel = conversation.channel
    if not channel or channel.type != "whatsapp_cloud":
        raise HTTPException(status_code=400, detail="Template messages are only available on the official WhatsApp (Cloud API) channel")
    client = conversation.client
    decision = check_template_send(db, client)
    if not decision.allowed:
        raise HTTPException(status_code=409, detail=decision.reason)
    language = body.language or client.wa_template_language or "en"
    wamid = send_whatsapp_cloud_template(
        channel.external_id, channel.access_token, conversation.customer_phone, body.template_name, language, body.params,
    )
    if not wamid:
        raise HTTPException(status_code=502, detail="WhatsApp rejected the template (check the name, language and number of variables)")
    record_outbound(db, client.id, channel.id, conversation.id, "template", wamid, body.template_name)
    db.add(Message(conversation_id=conversation.id, role="assistant", content=f"[Template: {body.template_name}] " + " | ".join(body.params)))
    db.commit()
    return {"status": "sent", "wamid": wamid}


@app.get("/api/whatsapp/usage")
def whatsapp_usage(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.client_id:
        raise HTTPException(status_code=400, detail="This account isn't associated with a business yet")
    return monthly_usage(db, user.client)


# --- Orders ---------------------------------------------------------------


@app.get("/api/orders")
def list_orders(
    status: str | None = None, limit: int = 100, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if not user.client_id:
        return []
    query = db.query(Order).filter_by(client_id=user.client_id)
    if status:
        query = query.filter_by(status=status)
    orders = query.order_by(Order.id.desc()).limit(min(max(limit, 1), 500)).all()
    return [_order_to_dict(db, o) for o in orders]


class OrderUpdateRequest(BaseModel):
    seen: bool | None = None
    status: str | None = None
    delivery_address: str | None = None
    delivery_phone: str | None = None
    total: float | None = None


@app.patch("/api/orders/{order_id}")
def update_order(order_id: int, body: OrderUpdateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Seller moves an order through confirmed -> dispatched -> delivered /
    refused / returned (or cancelled), and can correct delivery details.
    Marking 'refused'/'returned' is what feeds the per-customer warning on
    that customer's next order."""
    order = db.query(Order).filter_by(id=order_id, client_id=user.client_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if body.status is not None:
        if body.status not in ORDER_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of {', '.join(ORDER_STATUSES)}")
        order.status = body.status
    if body.delivery_address is not None:
        order.delivery_address = body.delivery_address
    if body.delivery_phone is not None:
        order.delivery_phone = body.delivery_phone
    if body.total is not None:
        order.total = body.total
    if body.seen is not None:
        order.seen_at = datetime.datetime.utcnow() if body.seen else None
    elif order.seen_at is None:
        order.seen_at = datetime.datetime.utcnow()  # acting on it means it's been seen
    db.commit()
    db.refresh(order)
    return _order_to_dict(db, order)


# --- Leads + the Orders & Leads work queue --------------------------------


@app.get("/api/leads")
def list_leads(
    status: str | None = None, limit: int = 100, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if not user.client_id:
        return []
    query = db.query(Lead).filter_by(client_id=user.client_id)
    if status:
        query = query.filter_by(status=status)
    leads = query.order_by(Lead.updated_at.desc(), Lead.id.desc()).limit(min(max(limit, 1), 500)).all()
    return [_lead_to_dict(lead) for lead in leads]


class LeadUpdateRequest(BaseModel):
    seen: bool | None = None
    status: str | None = None
    notes: str | None = None
    contact_phone: str | None = None


@app.patch("/api/leads/{lead_id}")
def update_lead(lead_id: int, body: LeadUpdateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    lead = db.query(Lead).filter_by(id=lead_id, client_id=user.client_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if body.status is not None:
        if body.status not in LEAD_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of {', '.join(LEAD_STATUSES)}")
        lead.status = body.status
    if body.notes is not None:
        lead.notes = body.notes
    if body.contact_phone is not None:
        lead.contact_phone = body.contact_phone or None
    if body.seen is not None:
        lead.seen_at = datetime.datetime.utcnow() if body.seen else None
    elif lead.seen_at is None:
        lead.seen_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(lead)
    return _lead_to_dict(lead)


class MarkSeenRequest(BaseModel):
    kind: str  # orders | leads


@app.post("/api/work-queue/mark-seen")
def mark_all_seen(body: MarkSeenRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    model = {"orders": Order, "leads": Lead}.get(body.kind)
    if model is None:
        raise HTTPException(status_code=400, detail="kind must be 'orders' or 'leads'")
    updated = (
        db.query(model)
        .filter(model.client_id == user.client_id, model.seen_at.is_(None))
        .update({"seen_at": datetime.datetime.utcnow()}, synchronize_session=False)
    )
    db.commit()
    return {"updated": updated}


@app.get("/api/work-queue/summary")
def work_queue_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Counts behind the sidebar badges and the Orders & Leads stat row:
    one cheap call the portal polls, so nothing new goes unnoticed."""
    summary = {"new_orders": 0, "new_leads": 0, "needs_human": 0, "to_dispatch": 0, "out_for_delivery": 0,
               "open_leads": 0, "delivered_this_month": 0, "delivered_value_this_month": 0.0}
    if not user.client_id:
        return summary
    cid = user.client_id
    month_start = datetime.datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    orders = db.query(Order).filter(Order.client_id == cid)
    delivered = orders.filter(Order.status == "delivered", Order.updated_at >= month_start)
    summary.update({
        "new_orders": orders.filter(Order.seen_at.is_(None)).count(),
        "new_leads": db.query(Lead).filter(Lead.client_id == cid, Lead.seen_at.is_(None)).count(),
        "needs_human": db.query(Conversation).filter_by(client_id=cid, assignee_type="human").count(),
        "to_dispatch": orders.filter(Order.status == "confirmed").count(),
        "out_for_delivery": orders.filter(Order.status == "dispatched").count(),
        "open_leads": db.query(Lead).filter(Lead.client_id == cid, Lead.status.in_(OPEN_LEAD_STATUSES)).count(),
        "delivered_this_month": delivered.count(),
        "delivered_value_this_month": float(delivered.with_entities(func.coalesce(func.sum(Order.total), 0)).scalar() or 0),
    })
    return summary


@app.post("/api/conversations/{conversation_id}/takeover")
def takeover_conversation(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    conversation = _get_owned_conversation(conversation_id, user, db)
    conversation.assignee_type = "human"
    conversation.assigned_user_id = user.id
    db.commit()
    return {"status": "ok"}


@app.post("/api/conversations/{conversation_id}/handback")
def handback_conversation(conversation_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    conversation = _get_owned_conversation(conversation_id, user, db)
    conversation.assignee_type = "ai"
    conversation.assigned_user_id = None
    conversation.attention_reason = None
    db.commit()
    return {"status": "ok"}


@app.get("/webhook/meta")
def verify_meta_webhook(request: Request):
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == settings.meta_webhook_verify_token:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    return Response(status_code=403)


@app.post("/webhook/meta")
async def receive_meta_message(request: Request, db: Session = Depends(get_db)):
    payload = await request.json()
    object_type = payload.get("object")  # "page" (Messenger) | "instagram" | "whatsapp_business_account"
    if object_type == "whatsapp_business_account":
        handled = 0
        for entry in payload.get("entry", []):
            waba_id = entry.get("id")
            for change in entry.get("changes", []):
                if change.get("field") == "messages":
                    _handle_whatsapp_cloud_change(db, waba_id, change.get("value", {}))
                    handled += 1
        return {"status": "ok", "handled": handled}

    if object_type not in ("page", "instagram"):
        return {"status": "ignored"}
    channel_type = "messenger" if object_type == "page" else "instagram"

    handled = 0
    for entry in payload.get("entry", []):
        page_id = entry.get("id")
        for messaging_event in entry.get("messaging", []):
            _handle_meta_message(db, channel_type, page_id, messaging_event)
            handled += 1
    return {"status": "ok", "handled": handled}


def _handle_meta_message(db: Session, channel_type: str, page_id: str, event: dict) -> None:
    message = event.get("message", {})
    if message.get("is_echo"):
        return  # our own outgoing message, reflected back — would loop otherwise
    text = message.get("text")
    sender_id = event.get("sender", {}).get("id")
    if not sender_id:
        return

    channel = db.query(Channel).filter_by(type=channel_type, external_id=page_id).first()
    if not channel or not channel.access_token:
        print(f"[meta_webhook] No {channel_type} channel/token for page_id={page_id}")
        return
    client = channel.client
    send_fn = send_facebook_message if channel_type == "messenger" else send_instagram_message

    if not text:
        # Attachments: photos get described, voice notes transcribed; stickers,
        # files, shares etc. are still ignored. Messenger/Instagram attachment
        # URLs are public CDN links — no token needed to download.
        for attachment in message.get("attachments") or []:
            url = (attachment.get("payload") or {}).get("url")
            kind = attachment.get("type")
            if not url or kind not in ("image", "audio"):
                continue
            try:
                resp = httpx.get(url, timeout=30, follow_redirects=True)
                resp.raise_for_status()
                if kind == "image":
                    text = _describe_photo_or_none(resp.content, resp.headers.get("content-type", "image/jpeg"), None)
                else:
                    text = transcribe_audio(resp.content, "voice.mp4") or None
            except Exception as e:
                print(f"[meta_webhook] Attachment ({kind}) handling failed: {e}")
            if text:
                break
        if not text:
            return

    conversation = (
        db.query(Conversation)
        .filter_by(channel_id=channel.id, customer_phone=sender_id)
        .order_by(Conversation.id.desc())
        .first()
    )
    if not conversation:
        conversation = Conversation(client_id=client.id, channel_id=channel.id, customer_phone=sender_id)
        db.add(conversation)
        db.commit()
        db.refresh(conversation)

        # Messenger/Instagram don't hand us a display name inline the way
        # WhatsApp's payload does — it takes a separate lookup (see
        # meta_client.py's get_*_participant_name), so only bother once per
        # conversation rather than on every incoming message.
        name_lookup = get_messenger_participant_name if channel_type == "messenger" else get_instagram_participant_name
        participant_name = name_lookup(channel.access_token, page_id, sender_id)
        if participant_name:
            conversation.customer_name = participant_name
            db.commit()

    db.add(Message(conversation_id=conversation.id, role="user", content=text))
    conversation.last_customer_message_at = datetime.datetime.utcnow()
    db.commit()

    if conversation.assignee_type == "human":
        return  # a human owns this thread — bot stays quiet, same as the WhatsApp webhook

    history = conversation.messages[:-1]
    result = get_bot_response(client, history, text)
    db.add(Message(conversation_id=conversation.id, role="assistant", content=result.reply_text))
    db.commit()
    send_fn(channel.access_token, sender_id, result.reply_text)

    if result.order_summary:
        _save_order(db, client, conversation, sender_id, result)
        # Owner notification (send_whatsapp_message in the WhatsApp webhook)
        # has no Messenger/Instagram equivalent yet — a business's owner
        # isn't necessarily reachable on the same channel a customer used.
        # The order is recorded either way; notifying the owner for
        # non-WhatsApp orders is a known gap until that's designed.
        print(f"[meta_webhook] Order recorded for {client.name!r} but owner notification isn't wired up for {channel_type} yet")
    # Leads/hand-offs land in the portal (Orders & Leads page, inbox); no
    # owner push on Messenger/Instagram, same known gap as orders above.
    _apply_lead_and_handoff(db, conversation, sender_id, result)


def _whatsapp_cloud_message_text(message: dict, access_token: str) -> str | None:
    """Turns any supported incoming WhatsApp Cloud message into the text the
    bot sees: typed text, template-button taps, list/button replies, photos
    (described by app/vision.py) and voice notes (transcribed by
    app/voice.py). Returns None for anything unsupported (video, stickers,
    documents, reactions, ...)."""
    kind = message.get("type")
    if kind == "text":
        return (message.get("text") or {}).get("body")
    if kind == "button":
        return (message.get("button") or {}).get("text")
    if kind == "interactive":
        interactive = message.get("interactive") or {}
        reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
        return reply.get("title")
    if kind == "image":
        image = message.get("image") or {}
        try:
            data, mime = download_whatsapp_media(image["id"], access_token)
        except Exception as e:
            print(f"[whatsapp_cloud_webhook] Image download failed: {e}")
            return None
        return _describe_photo_or_none(data, image.get("mime_type") or mime, image.get("caption"))
    if kind == "audio":
        audio = message.get("audio") or {}
        try:
            data, _mime = download_whatsapp_media(audio["id"], access_token)
            return transcribe_audio(data, "voice.ogg") or None
        except Exception as e:
            print(f"[whatsapp_cloud_webhook] Voice note handling failed: {e}")
            return None
    return None


def _send_cloud_service_message(
    db: Session, client: Client, channel: Channel, conversation: Conversation, to: str, text: str
) -> bool:
    """Free-form reply, only if the 24h window is open and the client is
    under its monthly service-message limit. Logged for usage tracking."""
    decision = check_service_send(db, client, conversation)
    if not decision.allowed:
        print(f"[whatsapp_policy] Not sending to {to} for {client.name!r}: {decision.reason}")
        return False
    wamid = send_whatsapp_cloud_message(channel.external_id, channel.access_token, to, text)
    if wamid:
        record_outbound(db, client.id, channel.id, conversation.id if conversation else None, "service", wamid)
    return wamid is not None


def _notify_owner_cloud(
    db: Session, client: Client, channel: Channel, alert_text: str, customer_label: str, summary: str,
    allow_template: bool = True,
) -> None:
    """Owner order alerts over the Cloud API. Free-form only works if the
    owner has messaged the business number in the last 24h (so the owner
    can keep it open by sending any message once a day); otherwise fall back
    to the configured utility template, which is billed and counted against
    the template limit. If neither works, the order is still in the
    dashboard — nothing is lost, just not pushed."""
    owner = client.owner_notify_number
    if not owner:
        return
    owner_conversation = (
        db.query(Conversation).filter_by(channel_id=channel.id, customer_phone=owner).order_by(Conversation.id.desc()).first()
    )
    if is_window_open(owner_conversation):
        if _send_cloud_service_message(db, client, channel, owner_conversation, owner, alert_text):
            return
    if client.wa_owner_alert_template and allow_template:
        decision = check_template_send(db, client)
        if decision.allowed:
            wamid = send_whatsapp_cloud_template(
                channel.external_id, channel.access_token, owner, client.wa_owner_alert_template,
                client.wa_template_language or "en", [customer_label, summary],
            )
            if wamid:
                record_outbound(db, client.id, channel.id, None, "template", wamid, client.wa_owner_alert_template)
                return
        else:
            print(f"[whatsapp_policy] Owner alert template not sent for {client.name!r}: {decision.reason}")
    print(f"[whatsapp_cloud_webhook] Owner alert for {client.name!r} not pushed (owner window closed, no template) — order is in the dashboard")


def _handle_whatsapp_cloud_change(db: Session, waba_id: str, value: dict) -> None:
    """WhatsApp Cloud API's webhook shape is unrelated to Messenger/
    Instagram's `entry[].messaging[]` — it's `entry[].changes[].value`,
    with the phone number under `metadata` and the customer's display name
    handed to us directly in `contacts` (no separate lookup needed, unlike
    Messenger/Instagram's get_*_participant_name)."""
    phone_number_id = value.get("metadata", {}).get("phone_number_id")
    if not phone_number_id:
        return

    # Delivery/read receipts for messages we sent — they carry Meta's own
    # pricing verdict (billable or not), which feeds the usage numbers.
    for status in value.get("statuses", []):
        try:
            apply_status_update(db, status)
        except Exception as e:
            db.rollback()
            print(f"[whatsapp_cloud_webhook] Status update failed: {e}")

    channel = db.query(Channel).filter_by(type="whatsapp_cloud", external_id=phone_number_id).first()
    if not channel or not channel.access_token:
        if value.get("messages"):
            print(f"[whatsapp_cloud_webhook] No channel/token for phone_number_id={phone_number_id}")
        return
    client = channel.client

    contacts_by_wa_id = {c["wa_id"]: c for c in value.get("contacts", []) if c.get("wa_id")}

    for message in value.get("messages", []):
        sender_id = message.get("from")
        if not sender_id:
            continue
        # Meta retries webhooks it didn't get a quick 200 for — skip any
        # message id we've already handled so the customer isn't answered twice.
        if not record_inbound(db, client.id, channel.id, message.get("id")):
            continue

        contact = contacts_by_wa_id.get(sender_id, {})
        customer_name = contact.get("profile", {}).get("name")

        conversation = (
            db.query(Conversation)
            .filter_by(channel_id=channel.id, customer_phone=sender_id)
            .order_by(Conversation.id.desc())
            .first()
        )
        if not conversation:
            conversation = Conversation(
                client_id=client.id, channel_id=channel.id, customer_phone=sender_id, customer_name=customer_name,
            )
            db.add(conversation)
            db.commit()
            db.refresh(conversation)
        elif customer_name and conversation.customer_name != customer_name:
            conversation.customer_name = customer_name  # profile names can change between messages
        # ANY customer message (even an unsupported sticker) opens/resets
        # the 24h customer service window on Meta's side, so track it first.
        conversation.last_customer_message_at = datetime.datetime.utcnow()
        db.commit()

        text = _whatsapp_cloud_message_text(message, channel.access_token)
        if not text:
            if message.get("type") in ("image", "audio"):
                _send_cloud_service_message(
                    db, client, channel, conversation, sender_id,
                    "Sorry, I couldn't open that — could you type your question or the product name?",
                )
            continue

        # The business owner messaging their own business number (e.g. to
        # keep their 24h window open for free order alerts) — don't let the
        # bot try to sell to them.
        if client.owner_notify_number and sender_id == client.owner_notify_number:
            db.add(Message(conversation_id=conversation.id, role="user", content=text))
            db.commit()
            continue

        db.add(Message(conversation_id=conversation.id, role="user", content=text))
        db.commit()

        if conversation.assignee_type == "human":
            continue  # a human owns this thread — bot stays quiet until handed back

        history = conversation.messages[:-1]
        result = get_bot_response(client, history, text)
        db.add(Message(conversation_id=conversation.id, role="assistant", content=result.reply_text))
        db.commit()
        _send_cloud_service_message(db, client, channel, conversation, sender_id, result.reply_text)

        if result.order_summary:
            order = _save_order(db, client, conversation, sender_id, result)
            customer_label = f"{conversation.customer_name} ({sender_id})" if conversation.customer_name else sender_id
            _notify_owner_cloud(db, client, channel, _order_alert_text(db, order, customer_label), customer_label, order.summary)
        for alert in _apply_lead_and_handoff(db, conversation, sender_id, result):
            # The owner-alert template is worded for orders, so non-order
            # alerts only go out free-form (inside the owner's 24h window).
            _notify_owner_cloud(db, client, channel, alert, "", "", allow_template=False)


# --- Per-client knowledge base (RAG) JSON API --------------------------------
# Same underlying logic (app/ingestion_service.py) as the /admin dashboard
# below — this JSON form is for scripts/integrations, guarded by X-Admin-Key
# instead of the dashboard's browser login.


@app.post("/clients/{client_id}/documents")
def upload_document(
    client_id: int, file: UploadFile = File(...), db: Session = Depends(get_db), _: None = Depends(require_admin)
):
    client = db.query(Client).filter_by(id=client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")

    source = ingest_file(db, client_id, file.filename, file.file.read())

    return {
        "id": source.id,
        "filename": source.filename,
        "status": source.status,
        "chunk_count": source.chunk_count,
        "error": source.error,
    }


@app.get("/clients/{client_id}/documents")
def list_documents(client_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    sources = db.query(KnowledgeSource).filter_by(client_id=client_id).order_by(KnowledgeSource.id.desc()).all()
    return [
        {
            "id": s.id,
            "filename": s.filename,
            "file_type": s.file_type,
            "chunk_count": s.chunk_count,
            "status": s.status,
            "error": s.error,
            "created_at": s.created_at,
        }
        for s in sources
    ]


@app.delete("/clients/{client_id}/documents/{source_id}")
def delete_document(client_id: int, source_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin)):
    source = db.query(KnowledgeSource).filter_by(id=source_id, client_id=client_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Document not found")
    delete_source_chunks(client_id, source_id)
    db.delete(source)
    db.commit()
    return {"status": "deleted"}


# --- Admin dashboard (server-rendered, HTTP Basic Auth) ----------------------
# Onboarding UI: assign a client to a WAWP account with a free instance slot,
# fill in its business info, and upload its knowledge base documents — all
# the things that used to require editing .env and running seed_client.py by
# hand. Single shared admin login (username "admin", password ADMIN_API_KEY)
# since this is for the platform operator, not self-serve by business owners.


def _account_options(db: Session) -> list[dict]:
    """Flattened view for template <select> options: id/label/instance_limit + used count."""
    return [
        {"id": acc.id, "label": acc.label, "instance_limit": acc.instance_limit, "used": len(acc.clients)}
        for acc in db.query(WawpAccount).order_by(WawpAccount.id).all()
    ]


@app.get("/admin")
def admin_root(_: None = Depends(require_admin_basic)):
    return RedirectResponse(url="/admin/clients")


@app.get("/admin/clients")
def admin_clients_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin_basic)):
    clients = db.query(Client).order_by(Client.id.desc()).all()
    rows = [
        {
            "client": c,
            "doc_count": db.query(KnowledgeSource).filter_by(client_id=c.id).count(),
            "order_count": db.query(Order).filter_by(client_id=c.id).count(),
        }
        for c in clients
    ]
    return templates.TemplateResponse("clients_list.html", {"request": request, "rows": rows})


@app.get("/admin/clients/new")
def admin_client_new_form(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin_basic)):
    return templates.TemplateResponse(
        "client_form.html", {"request": request, "wawp_accounts": _account_options(db)}
    )


@app.post("/admin/clients")
def admin_client_create(
    name: str = Form(...),
    wawp_account_id: str = Form(""),
    wa_phone_number_id: str = Form(...),
    owner_notify_number: str = Form(...),
    business_context: str = Form(""),
    db: Session = Depends(get_db),
    _: None = Depends(require_admin_basic),
):
    client = Client(
        name=name,
        wawp_account_id=int(wawp_account_id) if wawp_account_id else None,
        wa_phone_number_id=wa_phone_number_id,
        owner_notify_number=owner_notify_number,
        business_context=business_context,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    return RedirectResponse(url=f"/admin/clients/{client.id}", status_code=303)


@app.get("/admin/clients/{client_id}")
def admin_client_detail(
    client_id: int, request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin_basic)
):
    client = db.query(Client).filter_by(id=client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    documents = db.query(KnowledgeSource).filter_by(client_id=client_id).order_by(KnowledgeSource.id.desc()).all()
    recent_orders = (
        db.query(Order).filter_by(client_id=client_id).order_by(Order.id.desc()).limit(20).all()
    )
    return templates.TemplateResponse(
        "client_detail.html",
        {
            "request": request,
            "client": client,
            "wawp_accounts": _account_options(db),
            "documents": documents,
            "recent_orders": recent_orders,
            "wa_usage": monthly_usage(db, client),
        },
    )


@app.post("/admin/clients/{client_id}")
def admin_client_update(
    client_id: int,
    name: str = Form(...),
    wawp_account_id: str = Form(""),
    wa_phone_number_id: str = Form(...),
    owner_notify_number: str = Form(...),
    business_context: str = Form(""),
    wa_monthly_service_limit: int = Form(1000),
    wa_monthly_template_limit: int = Form(0),
    wa_owner_alert_template: str = Form(""),
    wa_template_language: str = Form("en"),
    db: Session = Depends(get_db),
    _: None = Depends(require_admin_basic),
):
    client = db.query(Client).filter_by(id=client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    client.wa_monthly_service_limit = wa_monthly_service_limit
    client.wa_monthly_template_limit = wa_monthly_template_limit
    client.wa_owner_alert_template = wa_owner_alert_template.strip() or None
    client.wa_template_language = wa_template_language.strip() or "en"
    client.name = name
    client.wawp_account_id = int(wawp_account_id) if wawp_account_id else None
    client.wa_phone_number_id = wa_phone_number_id
    client.owner_notify_number = owner_notify_number
    client.business_context = business_context
    db.commit()
    return RedirectResponse(url=f"/admin/clients/{client_id}", status_code=303)


@app.post("/admin/clients/{client_id}/documents")
def admin_client_upload_document(
    client_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: None = Depends(require_admin_basic),
):
    client = db.query(Client).filter_by(id=client_id).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    ingest_file(db, client_id, file.filename, file.file.read())
    return RedirectResponse(url=f"/admin/clients/{client_id}", status_code=303)


@app.post("/admin/clients/{client_id}/documents/{source_id}/delete")
def admin_client_delete_document(
    client_id: int, source_id: int, db: Session = Depends(get_db), _: None = Depends(require_admin_basic)
):
    source = db.query(KnowledgeSource).filter_by(id=source_id, client_id=client_id).first()
    if source:
        delete_source_chunks(client_id, source_id)
        db.delete(source)
        db.commit()
    return RedirectResponse(url=f"/admin/clients/{client_id}", status_code=303)


@app.get("/admin/wawp-accounts")
def admin_wawp_accounts_list(request: Request, db: Session = Depends(get_db), _: None = Depends(require_admin_basic)):
    accounts = db.query(WawpAccount).order_by(WawpAccount.id).all()
    for acc in accounts:
        acc.used = len(acc.clients)
    return templates.TemplateResponse("wawp_accounts_list.html", {"request": request, "accounts": accounts})


@app.get("/admin/wawp-accounts/new")
def admin_wawp_account_new_form(request: Request, _: None = Depends(require_admin_basic)):
    return templates.TemplateResponse("wawp_account_form.html", {"request": request})


@app.post("/admin/wawp-accounts")
def admin_wawp_account_create(
    label: str = Form(...),
    access_token: str = Form(...),
    instance_limit: int = Form(3),
    db: Session = Depends(get_db),
    _: None = Depends(require_admin_basic),
):
    db.add(WawpAccount(label=label, access_token=access_token, instance_limit=instance_limit))
    db.commit()
    return RedirectResponse(url="/admin/wawp-accounts", status_code=303)
