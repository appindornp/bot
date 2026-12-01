"""
WhatsApp Cloud API cost controls: the 24-hour customer service window and
per-client monthly message limits.

Meta's rules (as of the 1 October 2026 pricing change):
  * A customer message opens a 24h "customer service window" for that
    customer (each new customer message restarts the 24h).
  * Inside the window you can send free-form ("service") messages. Each
    business phone number gets 1,000 free service messages a month; from
    the 1,001st, Meta bills per delivered service message.
  * Outside the window ONLY pre-approved template messages can be sent,
    and every delivered template (marketing/utility/authentication) is
    billed.
  * Messages delivered inside a "free entry point" window (e.g. a customer
    who arrived from a Click-to-WhatsApp ad) are free — Meta reports that
    per message in the status webhook, which we record as `billable`.

So what this module enforces, per client per calendar month (UTC):
  * service messages   <= Client.wa_monthly_service_limit  (default 1000 = Meta's free tier)
  * template messages  <= Client.wa_monthly_template_limit (default 0 = off)
  * free-form only while the customer's 24h window is open.
A limit of -1 means unlimited.

Messenger and Instagram have their own 24h standard messaging window too
(free-form replies after it are rejected by Meta), so is_window_open() is
used for them as well — but they aren't billed, so no counting there.
"""

import datetime
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Client, Conversation, WhatsAppMessageLog

CUSTOMER_SERVICE_WINDOW = datetime.timedelta(hours=24)
META_FREE_SERVICE_MESSAGES_PER_MONTH = 1000
UNLIMITED = -1


@dataclass
class SendDecision:
    allowed: bool
    reason: str = ""


def _now() -> datetime.datetime:
    return datetime.datetime.utcnow()


def is_window_open(conversation: Conversation | None, now: datetime.datetime | None = None) -> bool:
    if conversation is None or conversation.last_customer_message_at is None:
        return False
    return (now or _now()) - conversation.last_customer_message_at < CUSTOMER_SERVICE_WINDOW


def window_expires_at(conversation: Conversation) -> datetime.datetime | None:
    if conversation.last_customer_message_at is None:
        return None
    return conversation.last_customer_message_at + CUSTOMER_SERVICE_WINDOW


def month_start(now: datetime.datetime | None = None) -> datetime.datetime:
    now = now or _now()
    return datetime.datetime(now.year, now.month, 1)


def _count_outbound(db: Session, client_id: int, kind: str, since: datetime.datetime) -> int:
    return (
        db.query(WhatsAppMessageLog)
        .filter(
            WhatsAppMessageLog.client_id == client_id,
            WhatsAppMessageLog.direction == "outbound",
            WhatsAppMessageLog.kind == kind,
            WhatsAppMessageLog.created_at >= since,
        )
        .count()
    )


def monthly_usage(db: Session, client: Client, now: datetime.datetime | None = None) -> dict:
    since = month_start(now)
    service_sent = _count_outbound(db, client.id, "service", since)
    template_sent = _count_outbound(db, client.id, "template", since)
    billable_reported = (
        db.query(WhatsAppMessageLog)
        .filter(
            WhatsAppMessageLog.client_id == client.id,
            WhatsAppMessageLog.direction == "outbound",
            WhatsAppMessageLog.billable.is_(True),
            WhatsAppMessageLog.created_at >= since,
        )
        .count()
    )
    return {
        "month": since.strftime("%Y-%m"),
        "service_sent": service_sent,
        "service_limit": client.wa_monthly_service_limit,
        "meta_free_service_messages": META_FREE_SERVICE_MESSAGES_PER_MONTH,
        "service_free_remaining": max(META_FREE_SERVICE_MESSAGES_PER_MONTH - service_sent, 0),
        "template_sent": template_sent,
        "template_limit": client.wa_monthly_template_limit,
        # What Meta itself reported as billable via status webhooks — the
        # ground truth for the invoice, lagging a little behind sends.
        "billable_reported_by_meta": billable_reported,
    }


def _under_limit(used: int, limit: int | None) -> bool:
    if limit is None or limit == UNLIMITED:
        return True
    return used < limit


def check_service_send(db: Session, client: Client, conversation: Conversation | None) -> SendDecision:
    """Can we send a free-form message to this customer right now?"""
    if not is_window_open(conversation):
        return SendDecision(
            False,
            "The 24-hour customer service window is closed (the customer hasn't messaged in the last 24h). "
            "Only an approved template message can be sent now.",
        )
    used = _count_outbound(db, client.id, "service", month_start())
    if not _under_limit(used, client.wa_monthly_service_limit):
        return SendDecision(
            False,
            f"Monthly WhatsApp reply limit reached ({used}/{client.wa_monthly_service_limit}). "
            "Raise wa_monthly_service_limit to allow more (messages beyond Meta's 1,000 free tier are billed).",
        )
    return SendDecision(True)


def check_template_send(db: Session, client: Client) -> SendDecision:
    """Can we send a (billed) template message this month?"""
    used = _count_outbound(db, client.id, "template", month_start())
    if not _under_limit(used, client.wa_monthly_template_limit):
        if not client.wa_monthly_template_limit:
            return SendDecision(False, "Business-initiated (template) WhatsApp messages are disabled for this business.")
        return SendDecision(
            False, f"Monthly template message limit reached ({used}/{client.wa_monthly_template_limit})."
        )
    return SendDecision(True)


def record_inbound(db: Session, client_id: int, channel_id: int | None, wamid: str | None) -> bool:
    """Returns False if this exact message was already processed — Meta
    re-delivers webhooks it didn't get a fast 200 for, and without this the
    bot would answer the same customer message twice."""
    if not wamid:
        return True
    db.add(WhatsAppMessageLog(client_id=client_id, channel_id=channel_id, wamid=wamid, direction="inbound"))
    try:
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def record_outbound(
    db: Session,
    client_id: int,
    channel_id: int | None,
    conversation_id: int | None,
    kind: str,
    wamid: str | None,
    template_name: str | None = None,
) -> None:
    db.add(WhatsAppMessageLog(
        client_id=client_id, channel_id=channel_id, conversation_id=conversation_id,
        wamid=wamid, direction="outbound", kind=kind, template_name=template_name,
    ))
    db.commit()


def apply_status_update(db: Session, status: dict) -> None:
    """Meta's `statuses[]` webhook entries carry `pricing: {billable,
    category, ...}` for each message we sent — record it so the usage
    numbers reflect what Meta will actually invoice."""
    wamid = status.get("id")
    pricing = status.get("pricing") or {}
    if not wamid or not pricing:
        return
    row = db.query(WhatsAppMessageLog).filter_by(wamid=wamid, direction="outbound").first()
    if not row:
        return
    if "billable" in pricing:
        row.billable = bool(pricing["billable"])
    if pricing.get("category"):
        row.pricing_category = pricing["category"]
    db.commit()
