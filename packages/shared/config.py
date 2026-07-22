from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    LLM_PROVIDER: str = "gemini"
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_API_KEY: str
    LOG_LEVEL: str = "DEBUG"
    DATABASE_URL: str
    REDIS_URL: str | None = None
    SUPABASE_JWT_SECRET: str | None = None
    SUPABASE_URL: str | None = None

    @field_validator("GEMINI_API_KEY", "DATABASE_URL")
    @classmethod
    def must_not_be_empty(cls, v: str) -> str:
        if not v:
            raise ValueError("must not be empty")
        return v

    @property
    def async_database_url(self) -> str:
        """
        Returns DATABASE_URL corrected for use with SQLAlchemy's
        async engine (asyncpg driver) and Neon's SSL requirement.

        Neon issues URLs as: postgresql://...?sslmode=require
        asyncpg needs:       postgresql+asyncpg://...?ssl=require
        """
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        url = url.replace("sslmode=require", "ssl=require")
        return url

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


config = Config()