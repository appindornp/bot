"""
WhatsApp Cloud API — Meta's official, self-serve way to connect WhatsApp,
via "Embedded Signup": a business clicks "Connect WhatsApp" in our
dashboard, Meta's own popup walks them through creating/linking a WhatsApp
Business Account (WABA) and phone number, and hands back a `code` plus the
`waba_id`/`phone_number_id` it just created — no admin step on our side.

This is a SEPARATE integration from the existing WAWP-based one
(app/whatsapp_client.py, app/models.py's Client.wawp_account) — that one is
admin-provisioned (you sign up for a WAWP account and assign instances by
hand) because WAWP has no self-serve OAuth-like flow of its own. Both save
into the same Channel table (type="whatsapp" for WAWP, "whatsapp_cloud" for
this one) so the rest of the app (inbox, orders, conversations) doesn't
care which one a message came through.

Embedded Signup shares the SAME Meta App as Messenger (meta_app_id/
meta_app_secret in settings) — it isn't a separate product with its own
credentials the way Instagram's standalone login is.

Flow, end to end:
  1. Frontend loads the Facebook JS SDK and calls FB.login() with our
     meta_whatsapp_config_id (see app/config.py) — this can't be done from
     the backend, it's a browser popup Meta itself renders.
  2. Meta's popup returns two things independently: an OAuth `code` (via
     FB.login's callback) and a `WA_EMBEDDED_SIGNUP` postMessage event
     carrying {waba_id, phone_number_id} — the frontend combines both
     before calling our backend.
  3. exchange_code_for_token() -> short-lived token for that WABA
  4. get_long_lived_whatsapp_token() -> long-lived token (~60 days — DOES
     expire; kept alive by main.py's background refresh job, same as
     Instagram's)
  5. subscribe_waba_to_webhook() -> tells Meta to start sending this WABA's
     messages to our webhook
  6. register_phone_number() -> required once before a number can send/
     receive anything via the Cloud API; needs a PIN for future two-step
     verification, which we generate and store (Channel.pin)
  7. get_phone_number_display_info() -> just for showing a real phone
     number instead of an opaque numeric ID in the dashboard
  8. send_whatsapp_cloud_message() -> replies
"""

import random

import httpx

from app.config import settings

GRAPH_API_BASE = f"https://graph.facebook.com/{settings.meta_graph_api_version}"


def exchange_code_for_token(code: str) -> str:
    """The Embedded Signup popup uses FB.login's JS-SDK flow, not a
    redirect — so there's no redirect_uri to match here, unlike Messenger's
    exchange_code_for_token in meta_client.py."""
    resp = httpx.get(f"{GRAPH_API_BASE}/oauth/access_token", params={
        "client_id": settings.meta_app_id,
        "client_secret": settings.meta_app_secret,
        "code": code,
    }, timeout=15)
    resp.raise_for_status()
    return resp.json()["access_token"]


def get_long_lived_whatsapp_token(short_lived_token: str) -> tuple[str, int]:
    """Returns (long_lived_token, expires_in_seconds) — roughly 60 days.
    Also what main.py's refresh job calls again later to renew a token
    that's approaching expiry — the exchange is the same call either way,
    just re-run on the current token instead of a fresh signup's code."""
    resp = httpx.get(f"{GRAPH_API_BASE}/oauth/access_token", params={
        "grant_type": "fb_exchange_token",
        "client_id": settings.meta_app_id,
        "client_secret": settings.meta_app_secret,
        "fb_exchange_token": short_lived_token,
    }, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    return body["access_token"], body.get("expires_in", 60 * 24 * 3600)


def subscribe_waba_to_webhook(waba_id: str, access_token: str) -> None:
    resp = httpx.post(f"{GRAPH_API_BASE}/{waba_id}/subscribed_apps", params={
        "access_token": access_token,
    }, timeout=15)
    resp.raise_for_status()


def generate_registration_pin() -> str:
    """A 6-digit PIN Meta requires for two-step verification on the phone
    number — any 6 digits works, it's not shown to or chosen by the
    business. Stored (Channel.pin) since re-registering later needs the
    same one, not a fresh one."""
    return f"{random.randint(0, 999999):06d}"


def register_phone_number(phone_number_id: str, access_token: str, pin: str) -> None:
    resp = httpx.post(f"{GRAPH_API_BASE}/{phone_number_id}/register", params={
        "access_token": access_token,
    }, json={"messaging_product": "whatsapp", "pin": pin}, timeout=15)
    resp.raise_for_status()


def get_waba_phone_number_ids(waba_id: str, access_token: str) -> list[str]:
    """Phone numbers on a WABA. Used when Embedded Signup's finish event
    doesn't name the number (it can omit it for WhatsApp Business app
    numbers connected via coexistence)."""
    resp = httpx.get(f"{GRAPH_API_BASE}/{waba_id}/phone_numbers", params={
        "fields": "id",
        "access_token": access_token,
    }, timeout=15)
    resp.raise_for_status()
    return [p["id"] for p in resp.json().get("data", [])]


def get_phone_number_display_info(phone_number_id: str, access_token: str) -> dict:
    """Returns {display_phone_number, verified_name} — phone_number_id
    itself is an opaque numeric ID, not something a business owner would
    recognize their own number by."""
    resp = httpx.get(f"{GRAPH_API_BASE}/{phone_number_id}", params={
        "fields": "display_phone_number,verified_name",
        "access_token": access_token,
    }, timeout=15)
    resp.raise_for_status()
    return resp.json()


def _post_message(phone_number_id: str, access_token: str, to: str, payload: dict) -> str | None:
    """Sends one message and returns Meta's message id (`wamid`), or None
    if the send failed. The wamid is what later status webhooks reference,
    so it's how app/whatsapp_policy.py ties Meta's billing report back to
    a message we sent."""
    try:
        resp = httpx.post(
            f"{GRAPH_API_BASE}/{phone_number_id}/messages",
            params={"access_token": access_token},
            json={"messaging_product": "whatsapp", "to": to, **payload},
            timeout=10,
        )
        resp.raise_for_status()
        messages = resp.json().get("messages") or [{}]
        return messages[0].get("id")
    except httpx.HTTPStatusError as e:
        print(f"[whatsapp_cloud_client] Failed to send message to {to}: {e} | response body: {e.response.text}")
    except httpx.HTTPError as e:
        print(f"[whatsapp_cloud_client] Failed to send message to {to}: {e}")
    return None


def send_whatsapp_cloud_message(phone_number_id: str, access_token: str, to: str, text: str) -> str | None:
    """Free-form (non-template) text. Meta only delivers these inside an
    open 24h customer service window — check app/whatsapp_policy.py first."""
    return _post_message(phone_number_id, access_token, to, {"type": "text", "text": {"body": text}})


def send_whatsapp_cloud_template(
    phone_number_id: str,
    access_token: str,
    to: str,
    template_name: str,
    language_code: str = "en",
    body_params: list[str] | None = None,
) -> str | None:
    """A pre-approved template — the only kind of message Meta allows
    OUTSIDE the 24h window, and always billed. The template must already be
    approved in WhatsApp Manager under this number's WABA. Template body
    variables can't contain newlines/tabs or 4+ spaces, so they're
    flattened here."""
    payload: dict = {"type": "template", "template": {"name": template_name, "language": {"code": language_code}}}
    if body_params:
        cleaned = [" ".join(str(p).split())[:1000] or "-" for p in body_params]
        payload["template"]["components"] = [
            {"type": "body", "parameters": [{"type": "text", "text": p} for p in cleaned]}
        ]
    return _post_message(phone_number_id, access_token, to, payload)


def download_whatsapp_media(media_id: str, access_token: str) -> tuple[bytes, str]:
    """Incoming images/voice notes arrive as a media id, not bytes. Two
    calls: look up the (short-lived) download URL, then fetch it — the
    download itself also needs the access token as a Bearer header."""
    meta = httpx.get(f"{GRAPH_API_BASE}/{media_id}", params={"access_token": access_token}, timeout=15)
    meta.raise_for_status()
    info = meta.json()
    resp = httpx.get(info["url"], headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    resp.raise_for_status()
    return resp.content, info.get("mime_type", "application/octet-stream")
