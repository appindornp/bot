# WhatsApp Order Bot — SaaS

A multi-tenant platform for businesses to automate WhatsApp (and soon
Instagram/Messenger) sales conversations with AI, backed by a per-client RAG
knowledge base, with a real inbox for human agents to take over any
conversation from the AI.

## Structure

```
backend/    FastAPI service — webhooks, bot engine, RAG pipeline, JSON API
frontend/   Next.js app — the portal businesses and agents log into
```

Each has its own README with setup details:

- [`backend/README.md`](backend/README.md) — WhatsApp integration (WAWP),
  the RAG knowledge base, the admin dashboard, and how the bot itself works.
- [`frontend/README.md`](frontend/README.md) — the web portal (in progress).

## Where things stand

- **WhatsApp**: fully working — AI replies, order detection, voice note
  transcription, per-client RAG knowledge base, multi-business onboarding
  via WAWP account pooling.
- **Instagram / Messenger**: not yet built. Planned as a shared "Meta"
  integration (both ride the same Graph API/webhook infrastructure), gated
  on Meta's App Review process for messaging permissions.
- **Frontend**: freshly scaffolded (Next.js, TypeScript, Tailwind). The
  `backend/`'s `/admin` server-rendered dashboard is the working onboarding
  tool for now; the Next.js portal is where real user accounts (business
  owners + agents, replacing the single shared admin login) and the unified
  inbox are being built.
- **Unified inbox**: in progress. Conversations are being generalized to be
  channel-agnostic and assignable — to AI, to a specific human agent, or to
  a teammate — so a human can take over any AI conversation and vice versa.

See `backend/README.md`'s "Where this goes next" section for backend-specific
gaps (retry/reliability, WAWP account provisioning is still a manual step).
