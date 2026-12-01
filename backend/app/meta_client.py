"""
Facebook Messenger and Instagram are two SEPARATE OAuth flows against two
different Meta products in the same Meta App, each with its own App
ID/Secret, token type, and Send API base URL:

  - Messenger: "Facebook Login for Business" — the classic flow, needs a
    Facebook Page, grants a Page access token (graph.facebook.com,
    doesn't expire).
  - Instagram: "Instagram API with Instagram Login" — Meta's newer
    standalone flow, no Facebook Page required, grants an Instagram-native
    token (graph.instagram.com, DOES expire ~60 days — no refresh job
    exists yet, see models.py's Channel.token_expires_at).

Both still share the same webhook infrastructure (main.py's /webhook/meta)
and the same `entry[].messaging[]` payload shape once connected. Everything
here follows Meta's public documented API shapes rather than a
reverse-engineered one (lower risk than the WAWP integration), but is
still unverified against a live App at the time this was written — no
Meta Developer App existed yet. Test each function against a real dev-mode
Page/Instagram account before trusting it in front of a real business.
"""

from urllib.parse import urlencode

import httpx

from app.config import settings

GRAPH_API_BASE = f"https://graph.facebook.com/{settings.meta_graph_api_version}"
IG_GRAPH_API_BASE = f"https://graph.instagram.com/{settings.meta_graph_api_version}"


# ============================================================================
# Facebook Messenger — Facebook Login for Business
#   1. get_facebook_oauth_redirect_url() -> send the owner to Facebook's consent screen
#   2. Facebook redirects to /api/meta/oauth/callback with a `code`
#   3. exchange_code_for_token() -> short-lived user token
#   4. get_long_lived_user_token() -> long-lived user token (~60 days)
#   5. list_pages() -> the Pages this user manages, each with its own
#      (non-expiring) Page access token
#   6. subscribe_page_to_webhook() -> tells Meta to start sending this
#      Page's messages to our webhook
#   7. send_facebook_message() -> replies
# ============================================================================

# `business_management` is needed if the Page is owned by a Business Manager
# rather than a personal account. Anything here requires Meta App Review to
# use with other people's Pages (not your own dev-mode Page/App).
FACEBOOK_OAUTH_SCOPES = ["pages_show_list", "pages_messaging", "pages_manage_metadata", "business_management"]


def get_facebook_oauth_redirect_url(state: str) -> str:
    """`state` should be a random, per-attempt token you can verify on
    callback (CSRF protection) — app/auth.py's create_oauth_state_token
    ties it to the logged-in user's client_id."""
    params = {
        "client_id": settings.meta_app_id,
        "redirect_uri": settings.meta_oauth_redirect_uri,
        "state": state,
        "scope": ",".join(FACEBOOK_OAUTH_SCOPES),
        "response_type": "code",
    }
    return f"https://www.facebook.com/{settings.meta_graph_api_version}/dialog/oauth?{urlencode(params)}"


def exchange_code_for_token(code: str) -> str:
    resp = httpx.get(f"{GRAPH_API_BASE}/oauth/access_token", params={
        "client_id": settings.meta_app_id,
        "client_secret": settings.meta_app_secret,
        "redirect_uri": settings.meta_oauth_redirect_uri,
        "code": code,
    }, timeout=15)
    resp.raise_for_status()
    return resp.json()["access_token"]


def get_long_lived_user_token(short_lived_token: str) -> str:
    resp = httpx.get(f"{GRAPH_API_BASE}/oauth/access_token", params={
        "grant_type": "fb_exchange_token",
        "client_id": settings.meta_app_id,
        "client_secret": settings.meta_app_secret,
        "fb_exchange_token": short_lived_token,
    }, timeout=15)
    resp.raise_for_status()
    return resp.json()["access_token"]


def list_pages(long_lived_user_token: str) -> list[dict]:
    """Returns [{id, name, access_token}, ...] for every Page this user
    manages. Page access tokens obtained this way (from a long-lived user
    token) don't expire on their own."""
    resp = httpx.get(f"{GRAPH_API_BASE}/me/accounts", params={
        "fields": "id,name,access_token",
        "access_token": long_lived_user_token,
    }, timeout=15)
    resp.raise_for_status()
    return [
        {"id": page["id"], "name": page["name"], "access_token": page["access_token"]}
        for page in resp.json().get("data", [])
    ]


def subscribe_page_to_webhook(page_id: str, page_access_token: str) -> None:
    resp = httpx.post(f"{GRAPH_API_BASE}/{page_id}/subscribed_apps", params={
        "subscribed_fields": "messages,messaging_postbacks",
        "access_token": page_access_token,
    }, timeout=15)
    resp.raise_for_status()


def get_page_name(page_access_token: str, page_id: str) -> str | None:
    """The Facebook Page's own name, for showing in the dashboard's channel
    list instead of the opaque numeric Page id. Returns None on any failure
    — the dashboard just falls back to the id."""
    try:
        resp = httpx.get(f"{GRAPH_API_BASE}/{page_id}", params={
            "fields": "name",
            "access_token": page_access_token,
        }, timeout=10)
        resp.raise_for_status()
        return resp.json().get("name") or None
    except httpx.HTTPError:
        return None


def get_messenger_participant_name(page_access_token: str, page_id: str, psid: str) -> str | None:
    """The direct per-PSID lookup (GET /{psid}?fields=first_name,last_name)
    has been locked down by Meta for years and reliably 400s ("missing
    permissions") even with a valid pages_messaging token. The
    conversations edge still exposes the same name via `participants`
    though, filterable down to the one thread via `user_id` — so this goes
    through that side door instead. Returns None on any failure (missing
    permission, deleted thread, rate limit, etc.) — the inbox just falls
    back to the raw PSID when this can't resolve a name."""
    try:
        resp = httpx.get(f"{GRAPH_API_BASE}/{page_id}/conversations", params={
            "fields": "participants",
            "user_id": psid,
            "access_token": page_access_token,
        }, timeout=10)
        resp.raise_for_status()
        threads = resp.json().get("data", [])
        if not threads:
            return None
        for participant in threads[0].get("participants", {}).get("data", []):
            if participant.get("id") != page_id and participant.get("name"):
                return participant["name"]
    except httpx.HTTPError:
        pass
    return None


def send_facebook_message(page_access_token: str, recipient_id: str, text: str) -> None:
    try:
        resp = httpx.post(
            f"{GRAPH_API_BASE}/me/messages",
            params={"access_token": page_access_token},
            json={"recipient": {"id": recipient_id}, "message": {"text": text}, "messaging_type": "RESPONSE"},
            timeout=10,
        )
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        print(f"[meta_client] Failed to send Messenger message to {recipient_id}: {e} | response body: {e.response.text}")
    except httpx.HTTPError as e:
        print(f"[meta_client] Failed to send Messenger message to {recipient_id}: {e}")


# ============================================================================
# Instagram — standalone "Instagram API with Instagram Login" (no Facebook
# Page required). A separate OAuth flow, App ID/Secret, and token from the
# Messenger flow above, even though both live in the same Meta App.
#   1. get_instagram_oauth_redirect_url() -> send the owner to Instagram's
#      own consent screen (instagram.com, not facebook.com)
#   2. Instagram redirects to /api/instagram/oauth/callback with a `code`
#   3. exchange_instagram_code_for_token() -> short-lived token + IG user id
#   4. get_instagram_long_lived_token() -> long-lived token (~60 days —
#      DOES expire; kept alive indefinitely by main.py's background job,
#      which calls refresh_instagram_token() before each one runs out)
#   5. send_instagram_message() -> replies, via graph.instagram.com
# ============================================================================

# Instagram's own permission names (distinct from instagram_basic /
# instagram_manage_messages used by the older Facebook-Login-based path).
INSTAGRAM_OAUTH_SCOPES = ["instagram_business_basic", "instagram_business_manage_messages"]


def get_instagram_oauth_redirect_url(state: str) -> str:
    params = {
        "client_id": settings.instagram_app_id,
        "redirect_uri": settings.instagram_oauth_redirect_uri,
        "state": state,
        "scope": ",".join(INSTAGRAM_OAUTH_SCOPES),
        "response_type": "code",
    }
    return f"https://www.instagram.com/oauth/authorize?{urlencode(params)}"


def exchange_instagram_code_for_token(code: str) -> tuple[str, str]:
    """Returns (short_lived_access_token, instagram_user_id). Unlike
    Facebook's flow, Instagram's token exchange is a POST with a
    form-encoded body, not a GET with query params, and returns the
    account's id directly alongside the token."""
    resp = httpx.post("https://api.instagram.com/oauth/access_token", data={
        "client_id": settings.instagram_app_id,
        "client_secret": settings.instagram_app_secret,
        "grant_type": "authorization_code",
        "redirect_uri": settings.instagram_oauth_redirect_uri,
        "code": code,
    }, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    return body["access_token"], str(body["user_id"])


def get_instagram_long_lived_token(short_lived_token: str) -> tuple[str, int]:
    """Returns (long_lived_token, expires_in_seconds) — roughly 60 days."""
    resp = httpx.get(f"{IG_GRAPH_API_BASE}/access_token", params={
        "grant_type": "ig_exchange_token",
        "client_secret": settings.instagram_app_secret,
        "access_token": short_lived_token,
    }, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    return body["access_token"], body["expires_in"]


def refresh_instagram_token(long_lived_token: str) -> tuple[str, int]:
    """Extends an existing long-lived token for another ~60 days. Unlike
    Facebook's Page tokens, Instagram has no non-expiring token type — this
    refresh is the only way to keep a connection alive indefinitely, and
    it's what main.py's background job (refresh_expiring_instagram_tokens)
    calls on a schedule so a business never has to reconnect manually.
    Meta requires the token be at least 24h old to refresh; calling this
    too early returns an error, which the caller should treat the same as
    any other refresh failure (log and retry next cycle)."""
    resp = httpx.get(f"{IG_GRAPH_API_BASE}/refresh_access_token", params={
        "grant_type": "ig_refresh_token",
        "access_token": long_lived_token,
    }, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    return body["access_token"], body["expires_in"]


def get_instagram_account_info(access_token: str) -> dict:
    """Returns {id, username} for display in the dashboard's channel list."""
    resp = httpx.get(f"{IG_GRAPH_API_BASE}/me", params={
        "fields": "user_id,username",
        "access_token": access_token,
    }, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    return {"id": str(body.get("user_id", body.get("id"))), "username": body.get("username", "")}


def subscribe_instagram_webhook(ig_user_id: str, access_token: str) -> None:
    """Mirrors subscribe_page_to_webhook() above, for the standalone
    Instagram Login flow. Unverified — added after noticing the original
    Instagram connect flow had no equivalent call at all, which may or may
    not be the reason no webhook traffic was arriving for a connected IG
    account; this endpoint shape is inferred from Meta's Page pattern, not
    confirmed against Instagram's own docs for this specific flow."""
    resp = httpx.post(f"{IG_GRAPH_API_BASE}/{ig_user_id}/subscribed_apps", params={
        "subscribed_fields": "messages",
        "access_token": access_token,
    }, timeout=15)
    resp.raise_for_status()


def get_instagram_participant_name(access_token: str, ig_user_id: str, sender_id: str) -> str | None:
    """Same `conversations?user_id=` side door as get_messenger_participant_name()
    above, on graph.instagram.com instead — but Instagram's participants
    only carry a `username` (e.g. "thepandaskiko"), never the `name` field
    Messenger's Facebook profiles return, confirmed once the app was
    published and this could actually be tested against a real reply.
    Returns None on any failure (missing permission, deleted thread, rate
    limit, etc.) — the inbox just falls back to the raw sender ID then."""
    try:
        resp = httpx.get(f"{IG_GRAPH_API_BASE}/{ig_user_id}/conversations", params={
            "fields": "participants",
            "user_id": sender_id,
            "access_token": access_token,
        }, timeout=10)
        resp.raise_for_status()
        threads = resp.json().get("data", [])
        if not threads:
            return None
        for participant in threads[0].get("participants", {}).get("data", []):
            if participant.get("id") != ig_user_id and participant.get("username"):
                return participant["username"]
    except httpx.HTTPError:
        pass
    return None


def send_instagram_message(access_token: str, recipient_id: str, text: str) -> None:
    try:
        resp = httpx.post(
            f"{IG_GRAPH_API_BASE}/me/messages",
            params={"access_token": access_token},
            json={"recipient": {"id": recipient_id}, "message": {"text": text}},
            timeout=10,
        )
        resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        print(f"[meta_client] Failed to send Instagram message to {recipient_id}: {e} | response body: {e.response.text}")
    except httpx.HTTPError as e:
        print(f"[meta_client] Failed to send Instagram message to {recipient_id}: {e}")
