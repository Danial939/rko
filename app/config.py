from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str = ""
    client_bot_token: str = ""
    rko_news_enabled: bool = False
    manager_username: str = ""
    subscription_gate_enabled: bool = False
    storefront_bridge_chat: str = "@south_player"
    main_subscription_chat: str = "@bank1r"
    main_subscription_username: str = "@bank1r"
    main_subscription_invite: str = ""
    storefront_bridge_invite: str = ""
    bridge_to_main_invite: str = ""
    owner_telegram_id: int | None = None
    database_url: str = "sqlite+aiosqlite:///data/rko_manager.db"
    timezone: str = "Europe/Moscow"
    webapp_url: str = ""
    tokenfast_api_key: str = ""
    tokenfast_base_url: str = "https://tokenfast.click/v1"
    tokenfast_model: str = "qwen3.8-flash"
    # Separate provider for PUBLIC product-card editorial tasks only.
    xerosharc_api_key: str = ""
    xerosharc_model: str = "gpt-6.1-sol"
    xerosharc_protocol: str = "chat_completions"
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def webapp_base(self) -> str:
        url = self.webapp_url.strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        return url

    def ensure_data_dir(self) -> None:
        if self.database_url.startswith("sqlite"):
            Path("data").mkdir(exist_ok=True)


settings = Settings()
