import os
from typing import Union

from pydantic import field_validator
from pydantic_settings import BaseSettings

_DEV_SECRET_KEY = "dev-insecure-secret-key-change-me"
_DEV_ADMIN_KEY = "dev-admin-key"


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    # WAWP account access_token and instance_id are no longer global — each
    # client business has its own instance, and each instance belongs to a
    # WawpAccount (app/models.py) managed from the /admin dashboard, since
    # one WAWP account only supports a handful of instances.
    wa_api_base_url: str = "https://api.wawp.net/v2"
    wa_verify_token: str = "dev-verify-token"
    # SQLite file locally; on Railway, reference the Postgres plugin's
    # ${{Postgres.DATABASE_URL}} (normalised to the psycopg driver below).
    database_url: str = "sqlite:///./bot.db"

    # Knowledge base (RAG) storage. If CHROMA_PATH is set, Chroma runs
    # embedded in this process and persists to that folder (production:
    # a Railway volume, e.g. /data/chroma). Otherwise it talks to a
    # standalone server (`chroma run --path ./chroma_data --port 8001`).
    chroma_path: str = ""
    chroma_host: str = "localhost"
    chroma_port: int = 8001

    # Shared admin secret: required as the `X-Admin-Key` header on the JSON
    # document endpoints, and as the password (username "admin") for the
    # HTTP Basic Auth-protected /admin dashboard. Change before deploying
    # anywhere reachable from the internet.
    admin_api_key: str = _DEV_ADMIN_KEY

    # Signs JWTs issued by /api/auth/login for the Next.js portal. Change
    # this before deploying anywhere beyond your own machine — anyone who
    # knows it can forge a valid login token for any user.
    secret_key: str = _DEV_SECRET_KEY

    # Origins allowed to call the JSON API with credentials (the Next.js
    # dev server by default). Add your deployed frontend's URL here too.
    # Accepts a JSON list or a comma-separated string.
    cors_origins: Union[list[str], str] = ["http://localhost:3000"]

    # Where the Meta OAuth callback (main.py) sends the browser back to
    # once a business's Facebook/Instagram channels are connected.
    frontend_base_url: str = "http://localhost:3000"

    # --- Facebook Login for Business (Messenger only) ---
    # From your Meta App's Settings > Basic (developers.facebook.com).
    meta_app_id: str = ""
    meta_app_secret: str = ""
    # A secret you make up yourself — Meta echoes it back during webhook
    # verification (main.py's /webhook/meta GET) to prove the subscription
    # request is really coming from your own App dashboard. Shared by both
    # the Messenger and Instagram webhook subscriptions below.
    meta_webhook_verify_token: str = "dev-meta-verify-token"
    # Where Facebook redirects after the OAuth consent screen — must exactly
    # match a URI registered in the Meta App's Facebook Login for Business
    # settings. Update to your ngrok/deployed URL when testing the flow.
    meta_oauth_redirect_uri: str = "http://localhost:8000/api/meta/oauth/callback"
    # Bump this when Meta deprecates the version (they give ~2 years notice).
    meta_graph_api_version: str = "v21.0"

    # --- Instagram API with Instagram Login (standalone, no Facebook Page) ---
    # From the same Meta App's "Instagram" product > API setup with Instagram
    # business login — these are a DIFFERENT id/secret pair than meta_app_id
    # above, shown in that product's own settings screen.
    instagram_app_id: str = ""
    instagram_app_secret: str = ""
    instagram_oauth_redirect_uri: str = "http://localhost:8000/api/instagram/oauth/callback"

    # --- WhatsApp Cloud API (official Meta API, via Embedded Signup) ---
    # A third, independent way for a business to connect WhatsApp, alongside
    # the WAWP-based one (app/whatsapp_client.py — admin-provisioned, no
    # OAuth). This one is self-serve like Messenger/Instagram: the business
    # clicks "Connect WhatsApp" and links their own number through Meta's
    # popup, no admin step needed. Uses the SAME Meta App as Messenger
    # (meta_app_id/meta_app_secret above) — Embedded Signup isn't a separate
    # app/product the way Instagram's standalone login is.
    #
    # meta_whatsapp_config_id can't be created via API — it comes from
    # Meta App Dashboard > WhatsApp > Configuration > (create one), which
    # bundles which permissions/Business Portfolio the signup popup grants.
    meta_whatsapp_config_id: str = ""

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, v: str) -> str:
        # Railway/Heroku hand out postgres:// or postgresql:// URLs; make
        # SQLAlchemy use psycopg 3 (the driver in requirements.txt).
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("cors_origins")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = [o for o in (part.strip() for part in v.split(",")) if o]
        return [o.rstrip("/") for o in v]

    class Config:
        env_file = ".env"
        extra = "ignore"  # tolerate leftover/unrecognized vars in .env instead of crashing on startup


settings = Settings()


def is_production() -> bool:
    # Railway sets RAILWAY_ENVIRONMENT_NAME on every deploy; APP_ENV lets
    # other hosts opt in.
    return bool(os.environ.get("RAILWAY_ENVIRONMENT_NAME")) or os.environ.get("APP_ENV") == "production"


def check_production_settings() -> None:
    """Refuse to boot a public deploy with the dev secrets — anyone could
    forge portal logins (SECRET_KEY) or open /admin (ADMIN_API_KEY)."""
    if not is_production():
        return
    problems = []
    if settings.secret_key == _DEV_SECRET_KEY or len(settings.secret_key) < 32:
        problems.append("SECRET_KEY must be set to a random string of 32+ characters")
    if settings.admin_api_key == _DEV_ADMIN_KEY:
        problems.append("ADMIN_API_KEY must be changed from the dev default")
    if problems:
        raise RuntimeError("Unsafe production config: " + "; ".join(problems))
