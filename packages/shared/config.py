from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    LLM_PROVIDER: str = "gemini"

    GEMINI_MODEL: str = "gemini-2.5-flash"

    GEMINI_API_KEY: str

    LOG_LEVEL: str = "DEBUG"

    POSTGRES_URL: str

    REDIS_URL: str

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


config = Config()