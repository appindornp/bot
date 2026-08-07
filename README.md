# WhatsApp Order Bot — MVP

Handles WhatsApp sales conversations automatically: answers customer questions,
takes orders, and notifies the business owner when a deal is confirmed. No
payment handling — that's intentionally left out for now.

## How it's structured

```
app/
  config.py          Settings loaded from .env
  db.py               Database setup (SQLite by default, swap to Postgres later)
  models.py           Client, Conversation, Message, Order tables
  bot_engine.py        <-- the actual "product": LLM conversation + order detection
  whatsapp_client.py   Sends messages out via WhatsApp Cloud API / your BSP
  main.py              FastAPI webhook (receives incoming WhatsApp messages)
seed_client.py         Adds one test business to the database
test_conversation.py   Chat with the bot in your terminal, no WhatsApp needed
```

One client = one business. The `Client` table is what makes this reusable
across many businesses without duplicating code — each client has its own
`business_context` describing their products/services and rules, and its own
`wa_phone_number_id` so incoming webhooks route to the right business.

## Step 1 — Test the conversation logic (no WhatsApp needed yet)

This is the fastest way to know if the core idea actually works, before
touching any WhatsApp setup.

```bash
pip install -r requirements.txt --break-system-packages
cp .env.example .env
# edit .env and add your ANTHROPIC_API_KEY
python seed_client.py
python test_conversation.py
```

Try messages like "what's on the menu", "I want 2 chicken momo fried", then
confirm the order when the bot asks. Watch for the `ORDER CONFIRMED` line —
that's the moment your product's core value happens.

Edit `seed_client.py` to describe *your own* test business (or a client's) and
re-run to see how the same code adapts to different businesses just from the
`business_context` text.

## Step 2 — Connect it to real WhatsApp (WAWP)

This app is wired up for [WAWP](https://wawp.net) (`api.wawp.net/v2`), not
Meta's raw Cloud API — WAWP's request/webhook shapes are its own thing, not a
passthrough of Meta's.

1. In the WAWP dashboard, grab your account **Access Token** and your
   instance's **Instance ID**.
2. Put them in `.env`: `WA_API_TOKEN`, `WA_INSTANCE_ID`, and
   `OWNER_NOTIFY_NUMBER` (the owner's WhatsApp number for order alerts).
   (`WA_API_BASE_URL` is already set to `https://api.wawp.net/v2`.)
3. Run `python seed_client.py` — it reads those `.env` values into the test
   `Client` row. Re-run it any time you change them in `.env`; no code edits
   needed. (The DB column is still named `wa_phone_number_id` for historical
   reasons, but for WAWP it holds the Instance ID — that's what routes
   incoming webhooks to the right `Client` row.)

   
4. Run the server: `uvicorn app.main:app --reload`
5. Expose it publicly for testing (e.g. `ngrok http 8000`).


6. Register the webhook with WAWP directly via their API — not through the
   `/webhook` GET route in this app, which is Meta-specific and unused here:
   `POST https://api.wawp.net/v2/webhook/set` with `access_token`,
   `instance_id`, `events=["message"]`, and `url=https://<your-ngrok>/webhook`.
7. Message your test WhatsApp number from your phone and watch it work.

## Notes on `whatsapp_client.py` and the webhook shape

- **Outgoing** (`whatsapp_client.py`): `POST /send/text` with
  `instance_id` / `access_token` / `chatId` / `message` all in the JSON body
  (no bearer header). `chatId` is passed through as-is if it already looks
  like a JID (`@c.us`, `@g.us`, or WhatsApp's newer privacy-preserving
  `@lid` addresses) — only a bare phone number gets `@c.us` appended.
- **Incoming** (`main.py`'s `/webhook` POST): confirmed against a real
  captured payload (WAWP's WAHA engine), which differs from their docs
  summary — `instance_id` lives at `payload.metadata.instance_id`, not a
  top-level `session` field (that's an unrelated internal session slug).
  There's no `payload.type` field either; text vs. media is inferred from
  `hasMedia`, and `fromMe` is checked to skip echoes of the bot's own
  outgoing messages. Real shape:
  `{"event": "message", "metadata": {"instance_id": "..."}, "payload": {"from": "...@lid", "body": "...", "fromMe": false, "hasMedia": false}}`.

If you switch BSPs later, these are the two spots to adjust — the rest of the
app (bot logic, DB, order detection) doesn't care how messages get sent or
received.

## Where this goes next (not built yet, on purpose)

- **Multiple businesses onboarding themselves**: right now you add clients by
  running a script. A real product needs a signup form (or WhatsApp Embedded
  Signup) that creates a `Client` row automatically.
- **Owner dashboard**: a simple page to view orders and edit `business_context`
  without touching the database directly.
- **Retry/reliability**: `whatsapp_client.py` currently just logs failures. A
  production version should queue and retry failed sends.

Deliberately left out until the core loop is proven with a real business.
