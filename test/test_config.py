import pytest

from packages.shared.config import Config


def test_missing_env_var():
    with pytest.raises(Exception):
        Config()