from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    wa_api_base_url: str = "https://api.wawp.net/v2"
    wa_api_token: str = ""
    wa_instance_id: str = ""
    wa_verify_token: str = "dev-verify-token"
    owner_notify_number: str = ""
    database_url: str = "sqlite:///./bot.db"

    class Config:
        env_file = ".env"


settings = Settings()
