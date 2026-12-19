"""Owner-scoped authorization. No transaction spans a GitHub request."""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from packages.runtime.github_client import Connection, GitHub, GitHubError
from packages.runtime.github_grants import save_connection
from packages.runtime.integration_repository import IntegrationRepository, owned
from packages.runtime.integration_service import (
    DuplicateIntegrationError,
    Status,
    metadata_for_storage,
)
from packages.runtime.models import GitHubAttempt as Attempt
from packages.runtime.models import GitHubGrant, UserIntegration


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def verifier(cookie: str, state: str) -> str:
    return hmac.new(cookie.encode(), state.encode(), hashlib.sha256).hexdigest()


class AlreadyConnected(GitHubError):
    pass


class Authorization:
    def __init__(self, db: AsyncSession, github: GitHub):
        self.db = db
        self.github = github
        self.repo = IntegrationRepository(db)

    async def lock(self, owner: str) -> UserIntegration:
        row = await self.db.scalar(
            owned(owner)
            .where(UserIntegration.provider == "github")
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise GitHubError()
        return row

    async def issue(
        self, owner: str, cookie: str, stage: str, target: str | None
    ) -> str:
        state = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        values = dict(
            provider="github",
            state_hash=digest(state),
            browser_hash=digest(cookie),
            stage=stage,
            installation_id=target,
            created_at=now,
            expires_at=now + timedelta(minutes=10),
            consumed_at=None,
        )
        await self.db.execute(
            insert(Attempt)
            .values(user_id=owner, **values)
            .on_conflict_do_update(index_elements=["user_id"], set_=values)
        )
        cfg = self.github.settings
        if stage == "install":
            return f"https://github.com/apps/{cfg.app_slug}/installations/new?state={state}"
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(verifier(cookie, state).encode()).digest()
            )
            .decode()
            .rstrip("=")
        )
        return "https://github.com/login/oauth/authorize?" + urlencode(
            dict(
                client_id=cfg.client_id,
                redirect_uri=cfg.callback_url,
                state=state,
                code_challenge=challenge,
                code_challenge_method="S256",
            )
        )

    async def start(self, owner: str, cookie: str, target: str | None) -> str:
        async with self.db.begin():
            try:
                await self.repo.create_integration(owner, "github")
            except DuplicateIntegrationError:
                pass
            row = await self.lock(owner)
            if row.status == Status.ACTIVE:
                raise AlreadyConnected()
            if row.status != Status.PENDING:
                await self.repo.update_integration(owner, row.id, status=Status.PENDING)
            return await self.issue(owner, cookie, "oauth", target)

    async def consume(
        self, state: str, cookie: str, stage: str
    ) -> tuple[str, str | None]:
        if not state or not cookie or len(state) != 43 or len(cookie) != 43:
            raise GitHubError()
        async with self.db.begin():
            result = await self.db.execute(
                update(Attempt)
                .where(
                    Attempt.provider == "github",
                    Attempt.state_hash == digest(state),
                    Attempt.browser_hash == digest(cookie),
                    Attempt.stage == stage,
                    Attempt.consumed_at.is_(None),
                    Attempt.expires_at > func.clock_timestamp(),
                )
                .values(consumed_at=func.clock_timestamp())
                .returning(Attempt.user_id, Attempt.installation_id)
            )
            pair = result.one_or_none()
            if pair is None:
                raise GitHubError()
            return pair[0], pair[1]

    async def finish(
        self,
        owner: str,
        state: str,
        cookie: str,
        *,
        connection: Connection | None = None,
        next_stage: str | None = None,
        target: str | None = None,
    ) -> str | None:
        # Recheck after network I/O. Disconnect or a later connect wins.
        async with self.db.begin():
            row = await self.lock(owner)
            attempt = await self.db.scalar(
                select(Attempt)
                .where(
                    Attempt.user_id == owner,
                    Attempt.state_hash == digest(state),
                    Attempt.consumed_at.is_not(None),
                    Attempt.expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            )
            if not attempt or row.status != Status.PENDING:
                raise GitHubError()
            if next_stage:
                return await self.issue(owner, cookie, next_stage, target)
            if connection:
                await self.repo.record_verified_connection(owner, row.id)
                row.provider_account_id = str(connection.user.id)
                row.provider_username = connection.user.login
                row.installation_id = str(connection.installation)
                await save_connection(self.db, self.github, row, connection.grant)
                row.provider_metadata = metadata_for_storage(
                    {"account_type": connection.user.type}
                )
            else:
                await self.repo.update_integration(owner, row.id, status=Status.ERROR)
            return None


async def disconnect(db: AsyncSession, owner: str) -> None:
    async with db.begin():
        repo = IntegrationRepository(db)
        row = await repo.get_by_provider(owner, "github")
        if row:
            row = await repo.disconnect_integration(owner, row.id)
            row.provider_username = row.provider_account_id = row.installation_id = None
            row.provider_metadata = {}
            await db.execute(
                delete(GitHubGrant).where(GitHubGrant.integration_id == row.id)
            )
            await db.execute(delete(Attempt).where(Attempt.user_id == owner))
