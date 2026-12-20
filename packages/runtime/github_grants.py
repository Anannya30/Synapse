"""Expiring GitHub App user grants. Installation tokens never enter this module."""

import base64
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from packages.runtime.github_client import GitHub, Identity, UserToken
from packages.runtime.github_errors import (
    Forbidden,
    InstallationUnavailable,
    Reauthorize,
)
from packages.runtime.models import GitHubGrant, UserIntegration


class Repository(BaseModel):
    model_config = ConfigDict(strict=True)
    full_name: str = Field(pattern=r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")


class Repositories(BaseModel):
    model_config = ConfigDict(strict=True)
    total_count: int = Field(ge=0)
    repositories: list[Repository]


@dataclass(frozen=True)
class Access:
    owner: str
    integration: UUID
    installation: str
    generation: UUID
    token: SecretStr = field(repr=False)
    expires: datetime
    permissions: frozenset[str]
    repositories: tuple[str, ...]
    issue_write: bool = False


def cipher(gh: GitHub) -> AESGCM:
    secret = gh.settings.token_key
    if not secret:
        raise Reauthorize()
    try:
        key = base64.b64decode(secret.get_secret_value(), altchars=b"-_", validate=True)
        if len(key) != 32:
            raise ValueError()
        return AESGCM(key)
    except ValueError:
        raise Reauthorize() from None


def binding(gh: GitHub, row: UserIntegration, grant: GitHubGrant) -> bytes:
    return json.dumps(
        [
            gh.settings.client_id,
            row.user_id,
            str(row.id),
            row.provider_account_id,
            row.installation_id,
            str(grant.generation),
            grant.expires_at.timestamp(),
            grant.refresh_until.timestamp(),
        ]
    ).encode()


def seal(gh: GitHub, row: UserIntegration, pair: UserToken) -> GitHubGrant:
    if (
        not pair.refresh_token
        or not pair.expires_in
        or not pair.refresh_token_expires_in
    ):
        raise Reauthorize()
    access = pair.access_token.get_secret_value()
    refresh = pair.refresh_token.get_secret_value()
    if not access.startswith("ghu_") or not refresh.startswith("ghr_"):
        raise Reauthorize()
    now = datetime.now(UTC)
    grant = GitHubGrant(
        integration_id=row.id,
        generation=uuid4(),
        expires_at=now + timedelta(seconds=pair.expires_in),
        refresh_until=now + timedelta(seconds=pair.refresh_token_expires_in),
    )
    nonce = os.urandom(12)
    grant.sealed = nonce + cipher(gh).encrypt(
        nonce, json.dumps([access, refresh]).encode(), binding(gh, row, grant)
    )
    return grant


async def save_connection(
    db: AsyncSession, gh: GitHub, row: UserIntegration, pair: UserToken
) -> None:
    await db.execute(delete(GitHubGrant).where(GitHubGrant.integration_id == row.id))
    if gh.settings.token_key:
        db.add(seal(gh, row, pair))


class Grants:
    def __init__(self, gh: GitHub, factory: async_sessionmaker[AsyncSession]):
        self.gh = gh
        self.factory = factory

    async def credentials(self, owner: str, refresh: UUID | None = None) -> Access:
        # Lock in integration -> grant order, matching disconnect. Serialize rotating
        # refresh tokens across independent processes, not just within this loop.
        async with self.factory.begin() as db:
            row = await db.scalar(
                select(UserIntegration)
                .where(
                    UserIntegration.user_id == owner,
                    UserIntegration.provider == "github",
                )
                .with_for_update()
            )
            if (
                not row
                or row.status != "active"
                or not row.installation_id
                or not row.installation_id.isdecimal()
                or not row.provider_account_id
            ):
                raise InstallationUnavailable()
            grant = await db.get(GitHubGrant, row.id, with_for_update=True)
            if not grant:
                raise Reauthorize()
            try:
                access, renew = json.loads(
                    cipher(self.gh).decrypt(
                        grant.sealed[:12],
                        grant.sealed[12:],
                        binding(self.gh, row, grant),
                    )
                )
            except (InvalidTag, ValueError):
                raise Reauthorize() from None
            now = datetime.now(UTC)
            if (
                grant.expires_at <= now + timedelta(seconds=90)
                or grant.generation == refresh
            ):
                if grant.refresh_until <= now:
                    raise Reauthorize()
                cfg = self.gh.settings
                pair = await self.gh.request(
                    UserToken,
                    "",
                    form={
                        "grant_type": "refresh_token",
                        "client_id": cfg.client_id,
                        "client_secret": cfg.client_secret.get_secret_value(),
                        "refresh_token": renew,
                    },
                )
                rotated = seal(self.gh, row, pair)
                grant.generation, grant.sealed = rotated.generation, rotated.sealed
                grant.expires_at, grant.refresh_until = (
                    rotated.expires_at,
                    rotated.refresh_until,
                )
                access = pair.access_token.get_secret_value()
            return Access(
                owner,
                row.id,
                row.installation_id,
                grant.generation,
                SecretStr(access),
                grant.expires_at,
                frozenset(),
                (),
            )

    async def current(self, auth: Access) -> str:
        async with self.factory() as db:
            account = await db.scalar(
                select(UserIntegration.provider_account_id)
                .join(GitHubGrant)
                .where(
                    UserIntegration.user_id == auth.owner,
                    UserIntegration.provider == "github",
                    UserIntegration.id == auth.integration,
                    UserIntegration.status == "active",
                    UserIntegration.installation_id == auth.installation,
                    GitHubGrant.generation == auth.generation,
                    GitHubGrant.expires_at > datetime.now(UTC),
                )
            )
            if not account:
                raise Reauthorize()
            return account

    async def verify(self, auth: Access) -> Access:
        token = auth.token.get_secret_value()
        who = await self.gh.request(Identity, "/user", token=token)
        if str(who.id) != await self.current(auth) or who.type != "User":
            raise Reauthorize()
        app = await self.gh.verify(int(auth.installation))
        permissions = frozenset(
            k for k, v in app.permissions.items() if v in ("read", "write")
        )
        names: list[str] = []
        for page in range(1, 101):
            data = await self.gh.request(
                Repositories,
                f"/user/installations/{auth.installation}/repositories?per_page=100&page={page}",
                token=token,
            )
            names.extend(r.full_name for r in data.repositories)
            if len(names) >= data.total_count:
                break
            if not data.repositories:
                raise Forbidden()
        else:
            raise Forbidden()
        await self.current(auth)
        return Access(
            auth.owner,
            auth.integration,
            auth.installation,
            auth.generation,
            auth.token,
            auth.expires,
            permissions,
            tuple(sorted(set(names))),
            app.permissions.get("issues") == "write",
        )
