from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    LLM_PROVIDER: str = "gemini"
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_API_KEY: str
    LOG_LEVEL: str = "DEBUG"
    POSTGRES_URL: str
    REDIS_URL: str

    @field_validator("GEMINI_API_KEY", "POSTGRES_URL", "REDIS_URL")
    @classmethod
    def must_not_be_empty(cls, v: str) -> str:
        if not v:
            raise ValueError("must not be empty")
        return v

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


config = Config()