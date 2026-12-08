from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str = ""
    owner_telegram_id: int | None = None
    database_url: str = "sqlite+aiosqlite:///data/rko_manager.db"
    timezone: str = "Europe/Moscow"
    webapp_url: str = ""
    tokenfast_api_key: str = ""
    tokenfast_base_url: str = "https://tokenfast.click/v1"
    tokenfast_model: str = "qwen3.8-flash"
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def ensure_data_dir(self) -> None:
        if self.database_url.startswith("sqlite"):
            Path("data").mkdir(exist_ok=True)


settings = Settings()
