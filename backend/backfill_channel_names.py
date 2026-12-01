"""One-off: fill in Channel.display_name for messenger / instagram channels
that were connected before the connect flow started saving it.

Uses each channel's own stored access_token to ask Meta for the Page name
(messenger) or account username (instagram). whatsapp_cloud channels already
get their display_name at connect time; whatsapp (WAWP) channels have no
name to fetch. Safe to re-run — it only touches rows still missing a name.

Usage: python backfill_channel_names.py
"""

from app.db import SessionLocal
from app.models import Channel
from app.meta_client import get_page_name, get_instagram_account_info

db = SessionLocal()

channels = (
    db.query(Channel)
    .filter(Channel.type.in_(["messenger", "instagram"]))
    .filter((Channel.display_name.is_(None)) | (Channel.display_name == ""))
    .all()
)

if not channels:
    print("Nothing to backfill — every messenger/instagram channel already has a name.")

for channel in channels:
    if not channel.access_token:
        print(f"channel {channel.id} ({channel.type}): no stored token, skipping")
        continue
    try:
        if channel.type == "messenger":
            name = get_page_name(channel.access_token, channel.external_id)
        else:
            name = get_instagram_account_info(channel.access_token).get("username") or None
    except Exception as e:  # network / token expired / permissions
        print(f"channel {channel.id} ({channel.type}): lookup failed — {e}")
        continue

    if name:
        channel.display_name = name
        db.commit()
        print(f"channel {channel.id} ({channel.type}, {channel.external_id}) -> {name}")
    else:
        print(f"channel {channel.id} ({channel.type}): Meta returned no name")

db.close()
