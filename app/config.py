from decimal import Decimal
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    database_url: str = "sqlite:///./data/kuber_gold.db"
    gold_price_per_gram_inr: Decimal = Decimal("7850.00")
    price_max_stale_seconds: int = 300
    min_purchase_inr: Decimal = Decimal("10.00")
    max_purchase_inr: Decimal = Decimal("500000.00")
    log_file_path: str = "./logs/user_journeys.jsonl"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()