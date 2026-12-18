"""Never inherit a hosted database from .env or the parent shell."""

import os
import re

import pytest
from sqlalchemy.engine import make_url

target = os.getenv("SYNAPSE_TEST_DATABASE_URL")
if target:
    url = make_url(target)
    if (
        url.drivername not in {"postgresql", "postgresql+asyncpg"}
        or url.host != "127.0.0.1"
        or url.query
        or not re.fullmatch(r"synapse_test(?:_[a-z0-9]+)?", url.database or "")
    ):
        raise pytest.UsageError("Use a dedicated loopback synapse_test database")
os.environ["DATABASE_URL"] = target or "postgresql://127.0.0.1:1/synapse_test"
if not os.getenv("GEMINI_API_KEY"):
    from dotenv import load_dotenv

    load_dotenv(override=False)
    os.environ.setdefault("GEMINI_API_KEY", "offline")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if not target:
        for item in items:
            if {"db_session", "session_factory", "migration_db"} & set(
                getattr(item, "fixturenames", ())
            ):
                item.add_marker(
                    pytest.mark.skip(reason="Set SYNAPSE_TEST_DATABASE_URL")
                )
