"""
Configures the Meta App's webhook subscription for the "page" (Messenger),
"instagram", and "whatsapp_business_account" (WhatsApp Cloud API) objects
via the Graph API directly, instead of hand-toggling one field at a time in
the App Dashboard's API Setup screen (~100 rows, alphabetical, the field
you want buried in the middle).

This calls the exact same endpoint the dashboard's toggle switches call
(POST /{app-id}/subscriptions), so the result is identical to doing it by
hand — just faster and repeatable (e.g. after rotating the ngrok domain).
All three objects live under the same META_APP_ID's Webhooks product even
though Instagram's and WhatsApp's OAuth/token flows work differently
(Instagram uses a separate INSTAGRAM_APP_ID; WhatsApp's Embedded Signup
shares meta_app_id but has no redirect_uri at all) — connecting an account
and subscribing its events to the app are separate Meta systems that just
happen to share one callback URL here.

Usage: python configure_meta_webhook.py
"""

from urllib.parse import urlparse

import httpx

from app.config import settings

# object -> fields to subscribe. "page" is Messenger; "instagram" is DMs on
# a connected Instagram business account; "whatsapp_business_account" is
# messages on a WhatsApp Cloud API number connected via Embedded Signup.
OBJECT_FIELDS = {
    "page": ["messages", "messaging_postbacks"],
    "instagram": ["messages"],
    "whatsapp_business_account": ["messages"],
}


def _default_callback_url() -> str:
    # No dedicated "public base URL" setting exists — instagram_oauth_redirect_uri
    # already has to point at the public tunnel (Instagram refuses a localhost
    # redirect_uri), so its scheme+host doubles as our best guess here.
    parsed = urlparse(settings.instagram_oauth_redirect_uri)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/webhook/meta"
    return ""


def main() -> None:
    app_token = f"{settings.meta_app_id}|{settings.meta_app_secret}"
    callback_url = _default_callback_url()

    if callback_url:
        confirm = input(f"Use callback URL {callback_url}? [Y/n] ").strip().lower()
        if confirm == "n":
            callback_url = ""

    if not callback_url:
        callback_url = input(
            "Public callback URL for /webhook/meta (e.g. https://<your-ngrok>.ngrok-free.dev/webhook/meta): "
        ).strip()

    for object_type, fields in OBJECT_FIELDS.items():
        print(f"\nSubscribing app {settings.meta_app_id} to object={object_type!r} fields={fields} at {callback_url} ...")
        resp = httpx.post(
            f"https://graph.facebook.com/v21.0/{settings.meta_app_id}/subscriptions",
            params={
                "object": object_type,
                "callback_url": callback_url,
                "fields": ",".join(fields),
                "verify_token": settings.meta_webhook_verify_token,
                "access_token": app_token,
            },
            timeout=15,
        )
        print(resp.status_code, resp.text)
        resp.raise_for_status()

    print("\nVerifying current subscription state (should list both 'page' and 'instagram'):")
    check = httpx.get(
        f"https://graph.facebook.com/v21.0/{settings.meta_app_id}/subscriptions",
        params={"access_token": app_token, "fields": "object,callback_url,active,fields"},
        timeout=15,
    )
    print(check.status_code, check.text)


if __name__ == "__main__":
    main()
