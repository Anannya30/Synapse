import pytest
from packages.shared.config import Config
from pydantic import ValidationError

def test_missing_env_var():
    with pytest.raises(ValidationError):
        Config(GEMINI_API_KEY="", POSTGRES_URL="", REDIS_URL="")