# Backend — WhatsApp Order Bot API

The FastAPI service: WhatsApp webhook, RAG knowledge base, WAWP account/client
onboarding, and (soon) the JSON API the `frontend/` Next.js app talks to. See
the repo root [`README.md`](../README.md) for how this fits into the overall
project.

Handles WhatsApp sales conversations automatically: answers customer questions,
takes orders, and notifies the business owner when a deal is confirmed. No
payment handling — that's intentionally left out for now.

## Running the server

The fastest path to a running backend. Everything below runs from inside
this `backend/` folder.

```bash
python -m venv venv               # skip if venv/ already exists
venv\Scripts\activate              # Windows — "source venv/bin/activate" on macOS/Linux
pip install -r requirements.txt

cp .env.example .env
# then edit .env — at minimum set GEMINI_API_KEY (also powers RAG embeddings)
# and GROQ_API_KEY or ANTHROPIC_API_KEY (see PROVIDER_ORDER in app/bot_engine.py)
```

Then, in two separate terminals (both from `backend/`):

```bash
# Terminal 1 — the RAG knowledge base's vector store. Optional: if it's not
# running, the bot still replies normally, just without document context.
chroma run --path ./chroma_data --port 8001

# Terminal 2 — the API server itself
uvicorn app.main:app --reload
```

The server is now up at `http://localhost:8000`. Useful things to open:

- `http://localhost:8000/admin` — the server-rendered ops dashboard
  (username `admin`, password = `ADMIN_API_KEY` from `.env`, default
  `dev-admin-key`) for onboarding businesses, WAWP accounts, and documents.
- `http://localhost:8000/docs` — FastAPI's interactive Swagger UI, useful
  for trying `/api/auth/*` and the other JSON endpoints by hand.

Tables (including brand new ones like `users`/`channels`) and any pending
column changes are created/applied automatically on startup — no separate
migration command to run (see `app/db.py`'s `run_migrations()`).

If you don't have a real WhatsApp business set up yet, skip straight to
**Step 1** below to try the conversation logic in your terminal instead.

## How it's structured

```
app/
  config.py          Settings loaded from .env
  db.py               Database setup (SQLite by default, swap to Postgres later) + run_migrations()
  models.py           Client, WawpAccount, User, Channel, Conversation, Message, Order, KnowledgeSource tables
  auth.py              Password hashing + JWT issue/verify for the portal (/api/auth/*)
  bot_engine.py        <-- the actual "product": LLM conversation + order detection
  whatsapp_client.py   Sends messages out via WAWP (WhatsApp)
  meta_client.py        OAuth + sending for Facebook Messenger / Instagram
  voice.py             Transcribes voice notes (Groq Whisper) before they hit bot_engine
  main.py              FastAPI webhooks (WhatsApp + Meta) + JSON API + /admin dashboard routes
  templates/            Server-rendered HTML for the /admin dashboard
seed_client.py         Adds one test business, for terminal-only testing (see Step 1)
test_conversation.py   Chat with the bot in your terminal, no WhatsApp needed
```

One client = one business. The `Client` table is what makes this reusable
across many businesses without duplicating code — each client has its own
`business_context` describing their tone/rules, and its own
`wa_phone_number_id` so incoming webhooks route to the right business.

A business's WAWP **instance** belongs to a WAWP **account** (`WawpAccount`
table) — WAWP caps each account at a handful of instances, so onboarding
more businesses than that means adding more WAWP accounts to the pool. See
**Admin dashboard** below for how instance/account assignment actually works.

For anything beyond a short tone/rules description (a full menu, price list,
FAQ, policy doc), see **RAG knowledge base** below — that's what keeps large
catalogs from being resent to the LLM on every single message.

```
app/
  document_parser.py   Turns an uploaded xlsx/csv/docx/pdf/txt into text chunks
  embeddings.py         Embeds chunks/queries via Gemini's free embedding API
  knowledge_base.py     Per-client Chroma collections: index + retrieve chunks
ingest_document.py      Index one file into a client's knowledge base from the CLI
```

## RAG knowledge base (per-client documents)

Instead of stuffing a business's entire catalog into `business_context` on
every LLM call (expensive and slow as it grows), documents are chunked,
embedded, and stored per-client in [ChromaDB](https://www.trychroma.com/).
On each incoming message, only the chunks relevant to that specific question
are retrieved and added to the prompt — token usage stays flat regardless of
how large a client's document set gets. `business_context` still exists, but
now it's just the short stuff: tone, delivery rules, anything that applies to
every reply. See `app/bot_engine.py`'s `build_system_prompt` for exactly how
the two are combined.

Supported formats: `.xlsx`/`.csv` (one row = one chunk — good for
menus/price lists), `.docx`/`.pdf`/`.txt` (chunked by paragraph — good for
FAQs/policies).

**Setup:**

1. Add a free `GEMINI_API_KEY` to `.env` (https://aistudio.google.com/apikey)
   — embeddings run through Gemini's free tier even if you're chatting via a
   different provider.
2. `pip install -r requirements.txt` (adds `chromadb` + parsing libraries).
3. Start a standalone Chroma server: `chroma run --path ./chroma_data --port 8001`
   (run from this `backend/` folder). Leave it running alongside `uvicorn`.
   If it's down, the bot still replies normally — RAG retrieval just
   silently returns no results.
4. Index a file for a client: `python ingest_document.py <client_id> path/to/menu.xlsx`.
   Re-running with the same filename replaces the old version instead of
   duplicating it.
5. Ask the bot something the file covers — the reply now pulls from it.

Same logic is exposed over HTTP — `POST/GET /clients/{client_id}/documents`,
`DELETE /clients/{client_id}/documents/{id}`, guarded by an `X-Admin-Key`
header (`ADMIN_API_KEY` in `.env`) — and through the **Admin dashboard**
below, which is the easier way to manage documents day-to-day.

## Step 1 — Test the conversation logic (no WhatsApp needed yet)

This is the fastest way to know if the core idea actually works, before
touching any WhatsApp setup. Run everything below from inside `backend/`.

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

1. Start the server (see **Running the server** above), then open
   `http://localhost:8000/admin` (username `admin`, password is
   `ADMIN_API_KEY` from `.env` — default `dev-admin-key`, change it).
2. **WAWP Accounts** page → add the WAWP account's **Access Token** (from the
   WAWP dashboard). One WAWP account supports a handful of instances (3 on
   the current plan) — add more accounts here as you outgrow that.
3. In the real WAWP dashboard, register the business's WhatsApp number as a
   new instance under that account, and grab the resulting **Instance ID**.
4. **Clients** page → **New client**: business name, pick the WAWP account
   from step 2, paste in the Instance ID from step 3, the owner's WhatsApp
   number (for order alerts), and a short tone/rules description. Upload any
   menus/FAQs/policy docs on the client's detail page (see **RAG knowledge
   base** above) — that's the full onboarding of a new business, no code or
   `.env` edits needed per-client anymore.
5. Expose the server publicly for testing (e.g. `ngrok http 8000`).
6. Register the webhook with WAWP directly via their API — not through the
   `/webhook` GET route in this app, which is Meta-specific and unused here:
   `POST https://api.wawp.net/v2/webhook/set` with that account's
   `access_token`, the client's `instance_id`, `events=["message"]`, and
   `url=https://<your-ngrok>/webhook`.
7. Message the business's WhatsApp number from your phone and watch it work.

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
- **Voice notes**: transcribed via Groq's Whisper API (`app/voice.py`) and
  fed into the exact same reply pipeline as a typed message — the bot
  doesn't know the difference. Media extraction assumes WAHA's documented
  shape, `payload.media.url` / `payload.media.mimetype`, which — unlike the
  text shape above — **hasn't been confirmed against a real captured voice
  note yet**. If a voice message gets silently ignored instead of replied to,
  add a print of the raw `message` dict in `main.py`'s webhook handler,
  send yourself a voice note, and check the logs for the actual field
  names, the same way the text shape above was originally figured out.

If you switch BSPs later, these are the two spots to adjust — the rest of the
app (bot logic, DB, order detection) doesn't care how messages get sent or
received.

## Facebook Messenger + Instagram

`app/meta_client.py` — **two separate OAuth flows**, not one, even though
both end up in the same Meta App and the same webhook:

- **Messenger**: "Facebook Login for Business" — needs a Facebook Page,
  grants a Page access token (`graph.facebook.com`) that doesn't expire.
- **Instagram**: "Instagram API with Instagram Login" — Meta's newer
  standalone flow, no Facebook Page required, grants an Instagram-native
  token (`graph.instagram.com`) that **does** expire (~60 days). Kept
  alive indefinitely by a background job in `app/main.py`
  (`_instagram_token_refresh_loop`), which checks every 12 hours and
  renews any channel's token within 7 days of expiring via
  `meta_client.refresh_instagram_token()` — a business never needs to
  reconnect manually. Only runs while the backend process itself stays up
  (it's an in-process loop, not a separate cron job), which is one more
  reason this needs real hosting rather than a dev machine + tunnel before
  handling real customers.

Both still land in the same `POST /webhook/meta`, routed by the top-level
`object` field (`"page"` vs `"instagram"`) the same way as before. Follows
Meta's public documented API shapes rather than a reverse-engineered one,
but **has not been tested against a real Meta App yet** (none existed when
this was built — only mock-based tests so far). Verify each step against
real traffic before trusting it for an actual business.

The dashboard's "Connect Facebook" / "Connect Instagram" buttons open
their OAuth flow in a **popup window**, not a full-page redirect — the
callback endpoints reply with a small HTML page that `postMessage`s the
result back to the dashboard and closes itself (`app/main.py`'s
`_oauth_popup_response`), rather than navigating anywhere.

Setup:
1. Create a Meta Developer App (developers.facebook.com). Add the
   **Messenger** product (for the Facebook flow) and, separately, the
   **Instagram** product → "API setup with Instagram business login" (for
   the Instagram flow) — each has its own App ID/Secret shown in that
   product's own settings page, even though it's the same overall App.
2. Facebook flow: add `META_APP_ID`, `META_APP_SECRET` to `.env`, and a
   test Facebook Page.
3. Instagram flow: add `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` to
   `.env`, and an Instagram professional account — no Facebook Page needed.
4. Pick your own `META_WEBHOOK_VERIFY_TOKEN`, and register your webhook URL
   (`https://<your-ngrok>/webhook/meta`) + that token in the App's Webhooks
   product settings. None of this needs App Review to test against your
   own Page/account — Review is only required to onboard other businesses.
5. From the frontend dashboard, click "Connect Facebook" or "Connect
   Instagram" — each opens its own popup, ending at
   `GET /api/meta/oauth/callback` or `GET /api/instagram/oauth/callback`,
   which stores a `Channel` row with the resulting token.
6. Message the connected Page/IG account — `POST /webhook/meta` should
   route it through the same `bot_engine`/RAG/assignment pipeline as
   WhatsApp, replying via the matching Send API for that channel type.

Known gap: order notifications to the business owner (`send_whatsapp_message`
in the WhatsApp webhook) have no Messenger/Instagram equivalent yet — orders
are still recorded, just not announced anywhere for these channels.

## WhatsApp Cloud API (official Meta API, self-serve)

A **second, independent** way to connect WhatsApp, alongside the WAWP-based
one above. The difference is who provisions the connection:

- **WAWP** (Step 2 above) — admin-provisioned. You sign up for a WAWP
  account by hand and assign instances to clients from `/admin`, because
  WAWP has no self-serve OAuth-like flow of its own.
- **WhatsApp Cloud API** (`app/whatsapp_cloud_client.py`) — self-serve,
  like Messenger/Instagram. A business clicks "Connect WhatsApp" in the
  dashboard and links their own number through Meta's own popup — no
  admin step needed. Uses the same `META_APP_ID`/`META_APP_SECRET` as
  Messenger; it isn't a separate product with its own credentials the way
  Instagram's standalone login is.

Both save into the same `Channel` table (`type="whatsapp"` for WAWP,
`"whatsapp_cloud"` for this one) — the rest of the app (inbox, orders,
`bot_engine`) doesn't care which one a message came through.

**The flow is "Embedded Signup," not a redirect** — Facebook/Instagram's
OAuth sends the browser to a URL and back (`oauthPopup.ts`); WhatsApp's
uses the Facebook JS SDK (`frontend/src/lib/whatsappEmbeddedSignup.ts`):
`FB.login()` opens Meta's popup, and the result arrives from two
*independent* sources that have to be combined by hand — an OAuth `code`
from `FB.login`'s own callback, and a `waba_id`/`phone_number_id` pair
from a separate `window.postMessage` event Meta's popup fires. Both are
sent together to `POST /api/whatsapp/oauth/callback`, which:

1. Exchanges the `code` for a token, then exchanges *that* for a
   long-lived one (~60 days — same expiring-token shape as Instagram's,
   kept alive by the same background job, see `main.py`'s
   `_refresh_expiring_tokens`).
2. Subscribes the WABA to our webhook (`subscribe_waba_to_webhook`).
3. Registers the phone number (`register_phone_number`) — required once
   before a number can send/receive anything via the Cloud API. Needs a
   PIN for two-step verification, which we generate ourselves and store
   (`Channel.pin`) since re-registering later needs the *same* one.

**Setup** (the part only you can do — none of this is scriptable via API):

1. In Meta App Dashboard, add the WhatsApp product to the app if it isn't
   there yet ("Add use cases" → "Connect with customers through WhatsApp").
2. **WhatsApp → Configuration** → create a signup configuration. This is
   what generates `META_WHATSAPP_CONFIG_ID` — set it in `.env`.
3. Same App Review / Business Verification requirements as Messenger's
   `pages_messaging` apply here to `whatsapp_business_management` /
   `whatsapp_business_messaging` before real (non-tester) businesses can
   connect — see the Facebook Messenger + Instagram section above; the
   same Development Mode restrictions apply until that clears.
4. Webhook: same App-level Webhooks screen as Messenger/Instagram — the
   `whatsapp_business_account` object needs its `messages` field
   subscribed too. `python configure_meta_webhook.py` handles all three
   objects (`page`, `instagram`, `whatsapp_business_account`) in one run.

**Incoming webhook shape** is unrelated to Messenger/Instagram's
`entry[].messaging[]` — it's `entry[].changes[].value`, with the phone
number under `metadata.phone_number_id` and the customer's display name
handed to us directly in `value.contacts[].profile.name` (no separate
lookup needed, unlike Messenger/Instagram's `get_*_participant_name`).

## Portal auth (JWT)

`app/auth.py` + `/api/auth/*` — separate from the `/admin` Basic Auth
login above, this is what the `frontend/` Next.js app (and any future
mobile app) authenticates against:

- `POST /api/auth/signup` — `{business_name, name, email, password}` →
  creates both a new `Client` (business) and its first `User` (role
  `owner`) in one step, returns a JWT.
- `POST /api/auth/login` — `{email, password}` → JWT.
- `GET /api/auth/me` — send `Authorization: Bearer <token>`, returns the
  current user + their business.

A `User` with `client_id = null` is a platform superadmin rather than
belonging to one business — there's no signup path for that yet, it's set
by hand in the database.

## Admin dashboard

`/admin` (server-rendered HTML, HTTP Basic Auth — username `admin`, password
`ADMIN_API_KEY`) is where you onboard and manage businesses instead of
editing `.env`/running scripts per-client:

- **Clients**: create/edit a business's info, assign it to a WAWP account +
  instance ID, view its recent orders.
- **WAWP Accounts**: the pool of WAWP accounts you've signed up for, each
  with its own access token and instance capacity — this is what lets many
  businesses' instances resolve to the right token when sending replies.
- Each client's detail page also manages its knowledge base documents (same
  underlying logic as `POST/GET/DELETE /clients/{id}/documents`, just via
  the browser instead of `X-Admin-Key`).

This predates the `frontend/` Next.js app and its real user accounts (see
root README) — it's kept working as a fallback/ops tool, but the Next.js
portal is where business owners and agents will actually log in.

## Where this goes next (not built yet, on purpose)

- **Retry/reliability**: `whatsapp_client.py` currently just logs failures. A
  production version should queue and retry failed sends.
- **WAWP account provisioning**: adding a new `WawpAccount` still means
  signing up for a new WAWP account by hand and pasting its token in — WAWP
  has no API for creating accounts, so this stays a manual step.

Deliberately left out until the core loop is proven with real businesses.

## WhatsApp Cloud API cost controls (`app/whatsapp_policy.py`)

Meta's rules since 1 October 2026: a customer message opens a **24h
customer service window**. Inside it, free-form replies ("service
messages") are allowed — the first **1,000 per business number per month
are free**, then each is billed. Outside the window only pre-approved
**template** messages can be sent, and every template is billed.

What the app enforces, per client per calendar month (UTC), set on the
client's page in `/admin`:

| Setting | Default | Meaning |
|---|---|---|
| `wa_monthly_service_limit` | 1000 | Max replies (AI + human). 1000 = stays inside Meta's free tier. -1 = unlimited, 0 = block |
| `wa_monthly_template_limit` | 0 | Max business-initiated template messages (always billed). 0 = off |
| `wa_owner_alert_template` | empty | Approved utility template for owner order alerts when the owner's own 24h window is closed |

- Free-form replies are refused once the customer's 24h window closes
  (inbox reply returns HTTP 409); use `POST /api/conversations/{id}/template`.
- Meta's webhook retries are de-duplicated by message id, so a slow reply
  never makes the bot answer twice.
- `statuses[].pricing` webhooks record what Meta actually bills —
  `GET /api/whatsapp/usage` shows sent vs. limit vs. billable.
- Tip for owners: send any message from the owner's phone to the business
  number once a day — that keeps the owner's window open so order alerts go
  free-form instead of via a billed template. The bot never replies to the
  owner's number.

## Orders (structured)

`finalize_order` now captures items (name, size/colour, qty, price),
customer name, delivery phone, address, COD/prepaid, delivery charge and
total. Statuses: `confirmed → dispatched → delivered | refused | returned`,
or `cancelled` — change them with `PATCH /api/orders/{id}`, list with
`GET /api/orders?status=`. Marking an order `refused`/`returned` makes the
same customer's next order alert carry a warning (per seller only).

## Photos and voice notes

Customer photos (WhatsApp Cloud, WAWP, Messenger, Instagram) are described
by `app/vision.py` (Gemini, then Claude) and handled like a typed message —
e.g. a screenshot of a post with "yo kati ho?". Voice notes on WhatsApp
Cloud and Messenger/Instagram are transcribed like WAWP's already were.
Replies follow the customer's language and script (Romanized Nepali,
Devanagari, Hindi, English).

## Tests

```bash
pip install pytest
python -m pytest tests -q
```
