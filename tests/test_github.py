"""Signed Supabase test JWTs, mock GitHub transport and real PostgreSQL."""

import asyncio
import base64
import hashlib
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import asyncpg  # type: ignore[import-untyped]
import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from packages.runtime.github_client import (
    PREFIX,
    GitHub,
    GitHubError,
    InstallationUnavailable,
)
from packages.runtime.github_tokens import InstallationTokens
from packages.runtime.integration_repository import IntegrationRepository
from packages.runtime.models import GitHubAttempt
from services.api import github as api
from tests import test_phase1 as phase1
from tests.test_phase1 import A, B, bearer

# Share signed-JWT and isolated PostgreSQL fixtures with the existing API tests.
clean = phase1.clean
client = phase1.client
jwks = phase1.jwks
migration_db = phase1.migration_db

pytestmark = pytest.mark.asyncio
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
pem = key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
root = "http://localhost:3000/dashboard.html?github="


class Provider:
    def __init__(self):
        self.ids = [42]
        self.issue = ""
        self.mints = 0
        self.exchanges = 0
        self.challenge = ""
        self.gate = None
        self.started = asyncio.Event()

    async def handle(self, r):
        path = r.url.path
        if path == "/login/oauth/access_token":
            self.exchanges += 1
            form = parse_qs(r.content.decode())
            self.challenge = (
                base64.urlsafe_b64encode(
                    hashlib.sha256(form["code_verifier"][0].encode()).digest()
                )
                .decode()
                .rstrip("=")
            )
            if self.issue == "timeout":
                raise httpx.ReadTimeout("private")
            if self.issue == "bad_code":
                return httpx.Response(200, json={"error": "bad_verification_code"})
            if self.issue == "rate":
                return httpx.Response(429, text="private")
            if self.gate:
                self.started.set()
                await self.gate.wait()
            return httpx.Response(200, json={"access_token": "temporary"})
        if path.startswith("/user"):
            assert r.headers["authorization"] == "Bearer temporary"
            if path == "/user":
                if self.issue == "malformed":
                    return httpx.Response(200, json={"id": "bad"})
                return httpx.Response(
                    200, json={"login": "octo", "id": 901, "type": "User"}
                )
            assert path == "/user/installations"
            return httpx.Response(
                200,
                json={
                    "total_count": len(self.ids),
                    "installations": [
                        {"id": i, "app_id": 8, "suspended_at": None} for i in self.ids
                    ],
                },
            )
        claims = jwt.decode(
            r.headers["authorization"].split()[1],
            key.public_key(),
            algorithms=["RS256"],
            issuer="Iv1.test",
        )
        assert 0 < claims["exp"] - claims["iat"] <= 600
        assert path.startswith("/app/installations/")
        if self.issue == "deleted":
            return httpx.Response(404)
        if self.issue == "permission":
            return httpx.Response(403)
        if path.endswith("/access_tokens"):
            assert r.method == "POST"
            self.mints += 1
            return httpx.Response(
                201,
                json={
                    "token": f"internal-{self.mints}",
                    "expires_at": (
                        datetime.now(UTC)
                        + timedelta(seconds=10 if self.issue == "expired" else 3600)
                    ).isoformat(),
                },
            )
        return httpx.Response(
            200,
            json={
                "id": int(path.split("/")[-1]),
                "app_id": 99 if self.issue == "foreign" else 8,
                "suspended_at": "today" if self.issue == "suspended" else None,
            },
        )


@pytest.fixture
def provider(monkeypatch):
    for k, v in dict(
        APP_ID="8",
        CLIENT_ID="Iv1.test",
        CLIENT_SECRET="sample",
        APP_SLUG="synapse-test",
        APP_PRIVATE_KEY=pem.replace("\n", "\\n"),
        CALLBACK_URL="http://localhost:8000" + PREFIX + "/callback",
        DASHBOARD_URL=root.split("?")[0],
    ).items():
        monkeypatch.setenv("GITHUB_" + k, v)
    p = Provider()
    gh = GitHub.configured()
    assert gh
    gh.transport = httpx.MockTransport(p.handle)
    monkeypatch.setattr(api, "configured", lambda: gh)
    return p


@pytest_asyncio.fixture
async def browser(client, provider, clean, monkeypatch):
    monkeypatch.setattr(api, "tokens", InstallationTokens(clean))
    client.headers["Authorization"] = bearer()
    return client


def query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


async def start(c, target=None):
    r = await c.post(PREFIX + "/connect", json={"installation_id": target})
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    assert set(r.json()) == {"authorization_url"}
    return query(r.json()["authorization_url"])


async def callback(c, state, **extra):
    r = await c.get(
        PREFIX + "/callback", params={"state": state, "code": "private", **extra}
    )
    assert r.status_code == 303 and "private" not in r.headers["location"]
    assert r.headers["referrer-policy"] == "no-referrer"
    return r.headers["location"]


async def activate(c, target=None):
    args = await start(c, target)
    assert await callback(c, args["state"]) == root + "connected"
    return args


async def status(c):
    r = await c.get(PREFIX + "/status")
    assert r.status_code == 200 and set(r.json()) == {
        "configured",
        "status",
        "username",
    }
    return r.json()


async def test_existing(browser, provider, clean):
    a = await activate(browser)
    assert (
        a["code_challenge_method"] == "S256"
        and a["code_challenge"] == provider.challenge
    )
    assert (await status(browser)) == {
        "status": "active",
        "configured": True,
        "username": "octo",
    }
    async with clean() as db:
        row = await IntegrationRepository(db).get_by_provider(A, "github")
        assert (
            row.provider_account_id,
            row.installation_id,
            row.provider_metadata,
        ) == ("901", "42", {"account_type": "User"})
        assert row.connected_at
        attempt = await db.get(GitHubAttempt, A)
        assert attempt.consumed_at and attempt.state_hash != a["state"]
    assert (await browser.post(PREFIX + "/connect")).status_code == 409


@pytest.mark.parametrize("match", [True, False])
async def test_install(browser, provider, match):
    provider.ids = []
    a = await start(browser)
    install = await callback(browser, a["state"])
    assert install.startswith("https://github.com/apps/synapse-test/installations/new?")
    state = query(install)["state"]
    assert state != a["state"]
    assert await callback(browser, state) == root + "failed"
    params = {"state": state, "installation_id": "42", "setup_action": "install"}
    url = (await browser.get(PREFIX + "/setup", params=params)).headers["location"]
    assert url.startswith("https://github.com/login/oauth/authorize?")
    assert (await browser.get(PREFIX + "/setup", params=params)).headers[
        "location"
    ] == root + "failed"
    provider.ids = [42, 71] if match else [71]
    assert await callback(
        browser, query(url)["state"], installation_id="71"
    ) == root + ("connected" if match else "failed")
    assert (await status(browser))["status"] == ("active" if match else "error")


@pytest.mark.parametrize(
    "issue",
    [
        "timeout",
        "rate",
        "permission",
        "malformed",
        "bad_code",
        "foreign",
        "suspended",
        "deleted",
        "cancel",
        "multiple",
    ],
)
async def test_rejection(browser, provider, issue):
    provider.issue = issue
    if issue == "multiple":
        provider.ids = [42, 71]
    a = await start(browser)
    assert (
        await callback(
            browser,
            a["state"],
            **({"error": "access_denied"} if issue == "cancel" else {}),
        )
        == root + "failed"
    )
    assert (await status(browser))["status"] == "error"
    assert await callback(browser, a["state"]) == root + "failed"


@pytest.mark.parametrize(
    "case", ["absent", "expired", "invalid", "cookie", "superseded", "disconnect"]
)
async def test_state(browser, provider, clean, case):
    a = await start(browser)
    state = a["state"]
    if case == "absent":
        state = ""
    if case == "invalid":
        state = "x" * 43
    if case == "expired":
        async with clean.begin() as db:
            await db.execute(
                update(GitHubAttempt)
                .where(GitHubAttempt.user_id == A)
                .values(expires_at=datetime.now(UTC))
            )
    if case == "cookie":
        browser.cookies.clear()
    if case == "superseded":
        await start(browser)
    if case == "disconnect":
        await browser.post(PREFIX + "/disconnect")
    assert await callback(browser, state) == root + "failed"
    assert not provider.exchanges


async def test_replay(browser, provider):
    state = (await start(browser))["state"]
    results = await asyncio.gather(callback(browser, state), callback(browser, state))
    assert sorted(results) == [root + "connected", root + "failed"]
    assert provider.exchanges == 1


async def test_disconnect_race(browser, provider):
    state = (await start(browser))["state"]
    provider.gate = asyncio.Event()
    task = asyncio.create_task(callback(browser, state))
    await asyncio.wait_for(provider.started.wait(), 5)
    await browser.post(PREFIX + "/disconnect")
    provider.gate.set()
    assert await task == root + "failed"
    assert (await status(browser))["status"] == "disconnected"


async def test_owner_and_replacement(browser, provider, clean):
    args = await start(browser)
    browser.headers["Authorization"] = bearer(B)
    assert await callback(browser, args["state"], user_id=B) == root + "connected"
    assert (await status(browser))["username"] is None
    await browser.post(PREFIX + "/disconnect")
    browser.headers["Authorization"] = bearer(A)
    assert (await status(browser))["status"] == "active"
    await browser.post(PREFIX + "/disconnect")
    async with clean() as db:
        row = await IntegrationRepository(db).get_by_provider(A, "github")
        assert row.disconnected_at and not any(
            [
                row.provider_username,
                row.installation_id,
                row.provider_account_id,
                row.provider_metadata,
            ]
        )
    provider.ids = [42, 77]
    await activate(browser, "77")
    async with clean() as db:
        assert (
            await IntegrationRepository(db).get_by_provider(A, "github")
        ).installation_id == "77"


async def test_rollback(browser, monkeypatch):
    original = IntegrationRepository.record_verified_connection

    async def broken(*args):
        await original(*args)
        raise SQLAlchemyError("private")

    monkeypatch.setattr(IntegrationRepository, "record_verified_connection", broken)
    a = await start(browser)
    assert await callback(browser, a["state"]) == root + "failed"
    assert (await status(browser))["status"] == "pending"
    assert await callback(browser, a["state"]) == root + "failed"


async def test_cache(browser, provider):
    await activate(browser)
    gh = api.require_github()
    results = await asyncio.gather(*(api.tokens.get(A, gh) for _ in range(5)))
    assert len(set(results)) == 1 and provider.mints == 1
    with pytest.raises(InstallationUnavailable):
        await api.tokens.get(B, gh)
    next(iter(api.tokens.cache.values())).expires_at = datetime.now(UTC) + timedelta(
        seconds=30
    )
    assert await api.tokens.get(A, gh) != results[0] and provider.mints == 2
    browser.headers["Authorization"] = bearer(B)
    await activate(browser)
    assert await api.tokens.get(B, gh) == "internal-3"
    await browser.post(PREFIX + "/disconnect")
    assert len(api.tokens.cache) == 1 and next(iter(api.tokens.cache))[0] == A
    with pytest.raises(InstallationUnavailable):
        await api.tokens.get(B, gh)


@pytest.mark.parametrize("reason", ["suspended", "deleted", "permission", "expired"])
async def test_stale(browser, provider, reason):
    await activate(browser)
    gh = api.require_github()
    if reason != "expired":
        await api.tokens.get(A, gh)
    provider.issue = reason
    with pytest.raises(GitHubError):
        await api.tokens.get(A, gh)
    assert not api.tokens.cache
    if reason in {"suspended", "deleted"}:
        assert (await status(browser))["status"] == "error"


async def test_config_and_auth(browser, monkeypatch):
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "")
    assert GitHub.configured() is None
    monkeypatch.setattr(api, "configured", lambda: None)
    assert not (await status(browser))["configured"]
    assert (await browser.post(PREFIX + "/connect")).status_code == 503
    assert (await browser.get("/integrations")).status_code == 200
    browser.headers.clear()
    for method, path in [
        ("GET", "status"),
        ("POST", "connect"),
        ("POST", "disconnect"),
    ]:
        assert (await browser.request(method, PREFIX + "/" + path)).status_code == 401


async def test_migration_roundtrip(migration_db):
    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            env={**os.environ, "DATABASE_URL": migration_db},
            check=True,
            capture_output=True,
        )

    migrate("upgrade", "8b21db44eb17")
    db = await asyncpg.connect(migration_db)
    try:
        await db.execute(
            "INSERT INTO user_integrations(id,user_id,provider) VALUES(gen_random_uuid(),$1,'github')",
            A,
        )
        migrate("upgrade", "head")
        assert (
            await db.fetchval("SELECT to_regclass('github_authorization_attempts')")
            is not None
        )
        migrate("downgrade", "8b21db44eb17")
        assert (
            await db.fetchval("SELECT to_regclass('github_authorization_attempts')")
            is None
        )
        assert await db.fetchval("SELECT user_id FROM user_integrations") == A
        migrate("upgrade", "head")
        migrate("check")
    finally:
        await db.close()


async def test_shared_registry(tmp_path):
    from packages.gateway_core.registry import ServerRegistry

    path = tmp_path / "servers.yaml"
    path.write_text("""servers:
  notes: {transport: stdio, command: python}
  github: {transport: stdio, command: docker}
  alias: {transport: stdio, command: docker, env: [GITHUB_PERSONAL_ACCESS_TOKEN]}
""")
    registry = ServerRegistry(path)
    registry.load_shared()
    assert registry.list_servers() == ["notes"]


async def test_callback_redaction():
    async def endpoint(scope, receive, send):
        assert scope["query_string"] == b""
        assert scope["state"]["github_query"]["code"] == "sample"

    scope = {
        "type": "http",
        "path": PREFIX + "/callback",
        "query_string": b"code=sample&state=test",
    }
    await api.ProtectCallbacks(endpoint)(scope, None, None)
    assert scope["query_string"] == b""


@pytest.mark.parametrize(
    "bad",
    ["http://example.org", "https://bad@localhost", "http://localhost:8000/a?next=bad"],
)
async def test_config_rejects_bad_origins(provider, monkeypatch, bad):
    monkeypatch.setenv("GITHUB_CALLBACK_URL", bad + PREFIX + "/callback")
    assert GitHub.configured() is None


async def test_callback_without_bearer(browser):
    state = (await start(browser))["state"]
    browser.headers.clear()
    assert await callback(browser, state) == root + "connected"


async def test_browser_preflight(browser):
    r = await browser.options(
        PREFIX + "/connect",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert (
        r.status_code == 200 and r.headers["access-control-allow-credentials"] == "true"
    )
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert (
        await browser.post(PREFIX + "/connect", json={"user_id": B})
    ).status_code == 422
    assert (
        await browser.post(
            PREFIX + "/connect", headers={"Content-Type": "application/json"}
        )
    ).status_code == 200


async def test_setup_cancellation(browser, provider):
    provider.ids = []
    install = await callback(browser, (await start(browser))["state"])
    result = await browser.get(
        PREFIX + "/setup",
        params={"state": query(install)["state"], "setup_action": "request"},
    )
    assert result.headers["location"] == root + "failed"
    assert (await status(browser))["status"] == "error"
