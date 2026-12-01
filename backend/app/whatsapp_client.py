"""
Sends outgoing WhatsApp messages via the WAWP API (https://api.wawp.net/v2).

WAWP's request shape is its own thing, not a proxy of Meta's Cloud API:
POST {base_url}/send/text with instance_id/access_token/chatId/message all
in the JSON body (no Bearer header). If you switch BSPs later, this is the
one file you should need to change.

access_token is per-WAWP-account (app/models.py: WawpAccount), not global —
one account can host up to a few instances, and a SaaS with many client
businesses will have several accounts, each with its own token. Callers
look it up via `client.wawp_account.access_token` and pass it in.
"""

import httpx

from app.config import settings


def send_whatsapp_message(access_token: str, instance_id: str, to: str, text: str) -> None:
    url = f"{settings.wa_api_base_url}/send/text"
    # WAWP addresses can be @c.us (phone), @g.us (group), or @lid (WhatsApp's
    # newer privacy-preserving linked ID) — pass any already-formatted JID
    # through as-is, and only append @c.us to a bare phone number.
    chat_id = to if "@" in to else f"{to}@c.us"
    payload = {
        "instance_id": instance_id,
        "access_token": access_token,
        "chatId": chat_id,
        "message": text,
    }

    try:
        resp = httpx.post(url, json=payload, timeout=10)
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        # In production: log this properly and consider a retry queue.
        # For now, we don't want a WhatsApp API hiccup to crash the webhook.
        print(f"[whatsapp_client] Failed to send message to {to}: {e} | response body: {e.response.text}")
    except httpx.HTTPError as e:
        print(f"[whatsapp_client] Failed to send message to {to}: {e}")


def download_media(url: str) -> bytes:
    """Downloads a voice note (or other media) referenced by an incoming
    webhook's payload.media.url. Unverified against a real WAWP voice
    message at the time this was written — if this 401s/404s, the URL
    likely needs an access_token or auth header WAWP doesn't document;
    check the response this raises and adjust here, the same way
    payload.metadata.instance_id and _data.Info.SenderAlt were figured out
    for text messages (see README)."""
    resp = httpx.get(url, timeout=20)
    resp.raise_for_status()
    return resp.content
