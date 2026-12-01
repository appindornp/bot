# Deploying to Railway

One Railway project with three parts:

| Service | What it is | Root Directory | Config file path |
|---|---|---|---|
| **Postgres** | Railway's database add-on (replaces `bot.db`) | — | — |
| **backend** | FastAPI API + webhooks, built from `backend/Dockerfile`. Chroma (knowledge base) runs inside it, saved on a volume. | `/backend` | `/backend/railway.json` |
| **frontend** | Next.js portal | `/frontend` | `/frontend/railway.json` |

Name the services exactly `backend` and `frontend`. The variable blocks below reference them by those names.

## 1. Push the code to GitHub

Railway deploys from your GitHub repo (`nawaj24/whatsapp-automation`). Commit and push the branch you want to deploy. `.env`, `bot.db`, `chroma_data/` and logs are git-ignored, so no secrets go up.

## 2. Create the project

1. In Railway: **New Project → Deploy from GitHub repo**, then pick the repo and branch.
2. **+ New → Database → PostgreSQL**.
3. Set up the backend service. Rename it `backend`, then:
   - Settings → Source → **Root Directory**: `/backend`
   - Settings → **Config file path**: `/backend/railway.json`. Railway doesn't look inside the root directory for this file, so the full path is needed.
   - Right-click the service → **Attach volume**, mount path `/data`
   - Settings → Networking → **Generate Domain**
4. Set up the frontend service. **+ New → GitHub repo** (same repo), rename it `frontend`, then:
   - Root Directory: `/frontend`
   - Config file path: `/frontend/railway.json`
   - Networking → **Generate Domain**

## 3. Backend variables

Open backend → Variables → **Raw Editor**, paste this block, and fill in the blanks.

Generate the two secrets with `openssl rand -hex 32` (or any 32+ character random string). The backend refuses to start if they're missing or left at the dev defaults.

```
DATABASE_URL=${{Postgres.DATABASE_URL}}
CHROMA_PATH=/data/chroma
SECRET_KEY=
ADMIN_API_KEY=

GEMINI_API_KEY=
GROQ_API_KEY=
ANTHROPIC_API_KEY=

CORS_ORIGINS=https://${{frontend.RAILWAY_PUBLIC_DOMAIN}}
FRONTEND_BASE_URL=https://${{frontend.RAILWAY_PUBLIC_DOMAIN}}

WA_API_BASE_URL=https://api.wawp.net/v2
META_APP_ID=
META_APP_SECRET=
META_WEBHOOK_VERIFY_TOKEN=
META_WHATSAPP_CONFIG_ID=
META_OAUTH_REDIRECT_URI=https://${{RAILWAY_PUBLIC_DOMAIN}}/api/meta/oauth/callback
INSTAGRAM_APP_ID=
INSTAGRAM_APP_SECRET=
INSTAGRAM_OAUTH_REDIRECT_URI=https://${{RAILWAY_PUBLIC_DOMAIN}}/api/instagram/oauth/callback
```

Copy the API keys and Meta values from your local `backend/.env`.

## 4. Frontend variable

```
NEXT_PUBLIC_API_URL=https://${{backend.RAILWAY_PUBLIC_DOMAIN}}
```

This value is built into the frontend when it's compiled. If the backend domain ever changes, **redeploy the frontend**.

## 5. Deploy and check

Deploy both services. The backend is healthy when `https://<backend-domain>/health` returns `{"status":"ok"}`. That check also confirms Postgres is reachable. Then open `https://<frontend-domain>/login`.

## 6. Bring your existing data over (optional, one time)

This copies the businesses, connected channels, chats and orders from your local `bot.db` into Railway's Postgres. Run it from `backend/` on your computer:

```
venv\Scripts\python -m pip install "psycopg[binary]==3.2.3"
venv\Scripts\python migrate_sqlite_to_postgres.py "<Postgres DATABASE_PUBLIC_URL>"
```

- Get the URL from Railway → Postgres → Variables → `DATABASE_PUBLIC_URL`. The plain `DATABASE_URL` only works inside Railway.
- Run it **right after the first deploy, before any real signups**. It refuses to run if the database already has businesses in it.
- Then redeploy the backend once.

The knowledge-base documents aren't stored in `bot.db`. Re-upload them from `https://<backend-domain>/admin` (username `admin`, password = your `ADMIN_API_KEY`).

## 7. Point Meta and WAWP at the new URLs

Replace the old ngrok address everywhere:

- **Meta App → Webhooks** (Messenger, Instagram, WhatsApp): callback `https://<backend-domain>/webhook/meta`, verify token = `META_WEBHOOK_VERIFY_TOKEN`.
- **Meta App → Facebook Login for Business → Valid OAuth Redirect URIs**: `https://<backend-domain>/api/meta/oauth/callback`.
- **Instagram → Business login settings → redirect URL**: `https://<backend-domain>/api/instagram/oauth/callback`.
- **Meta App → Settings → Basic → App Domains**, and **Facebook Login → Allowed Domains for the JavaScript SDK**: add the frontend domain. Embedded Signup for WhatsApp runs there.
- **WAWP**: re-register each instance's webhook to `https://<backend-domain>/webhook` (`POST https://api.wawp.net/v2/webhook/set`).

## Good to know

- Keep the backend at **1 replica**. The token-refresh job and the embedded Chroma both assume a single process, and a Railway volume can only attach to one replica anyway.
- Custom domain: add it under Networking. Then update `CORS_ORIGINS` and `FRONTEND_BASE_URL` (frontend domain) or `NEXT_PUBLIC_API_URL` (backend domain), plus the Meta and WAWP URLs above.
- Logs: open each service's **Deployments → View logs**.
- Local development is unchanged. Without `CHROMA_PATH` and `DATABASE_URL`, the backend still uses `bot.db` and the standalone Chroma server on port 8001.
