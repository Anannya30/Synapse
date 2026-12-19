"""GitHub App transport. No tokens cross the public API boundary."""

import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, TypeVar
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    ValidationError,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.runtime.github_errors import GitHubError as GitHubError
from packages.runtime.github_errors import (
    InstallationUnavailable as InstallationUnavailable,
)
from packages.runtime.github_errors import Reauthorize, Unavailable, response_error

T = TypeVar("T", bound=BaseModel)
PREFIX = "/integrations/github"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GITHUB_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    token_key: SecretStr | None = Field(
        default=None, validation_alias="SYNAPSE_GITHUB_TOKEN_KEY"
    )
    app_id: PositiveInt
    app_slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,99}$")
    client_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    client_secret: SecretStr
    app_private_key: SecretStr
    callback_url: str
    dashboard_url: str = "http://localhost:3000/dashboard.html"

    def validate_urls(self) -> None:
        for value, path in [
            (self.callback_url, PREFIX + "/callback"),
            (self.dashboard_url, "/dashboard.html"),
        ]:
            u = urlsplit(value)
            local = u.hostname in {"localhost", "127.0.0.1"}
            if (
                not u.hostname
                or not re.fullmatch(r"[a-zA-Z0-9.-]+(:[0-9]+)?", u.netloc)
                or (not u.port and ":" in u.netloc)
                or u.scheme not in ({"http", "https"} if local else {"https"})
                or value != f"{u.scheme}://{u.netloc}{path}"
            ):
                raise ValueError("Invalid GitHub redirect configuration")
        if not self.client_secret.get_secret_value().strip():
            raise ValueError("Missing client secret")


class Identity(BaseModel):
    model_config = ConfigDict(strict=True)
    id: PositiveInt
    login: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    type: Literal["User", "Organization"]


class Installation(BaseModel):
    model_config = ConfigDict(strict=True)
    id: PositiveInt
    app_id: PositiveInt
    suspended_at: str | None
    permissions: dict[str, str] = Field(default_factory=dict)


class Page(BaseModel):
    model_config = ConfigDict(strict=True)
    total_count: int = Field(ge=0)
    installations: list[Installation]


class UserToken(BaseModel):
    access_token: SecretStr
    expires_in: int | None = Field(None, gt=0, le=86400)
    refresh_token: SecretStr | None = None
    refresh_token_expires_in: int | None = Field(None, gt=0, le=366 * 86400)


class InstallationToken(BaseModel):
    token: SecretStr
    expires_at: AwareDatetime


@dataclass(frozen=True)
class Connection:
    user: Identity
    installation: int
    grant: UserToken = field(repr=False)


@dataclass
class GitHub:
    settings: Settings
    key: RSAPrivateKey = field(repr=False)
    transport: httpx.AsyncBaseTransport | None = None

    @classmethod
    def configured(cls) -> "GitHub | None":
        try:
            cfg = Settings()
            cfg.validate_urls()
            pem = cfg.app_private_key.get_secret_value().replace("\\n", "\n").encode()
            key = load_pem_private_key(pem, password=None)
            if isinstance(key, RSAPrivateKey) and key.key_size >= 2048:
                return cls(cfg, key)
        except (ValueError, TypeError, UnsupportedAlgorithm):
            pass
        return None

    def app_jwt(self) -> str:
        now = int(time.time())
        return jwt.encode(
            {"iss": self.settings.client_id, "iat": now - 60, "exp": now + 540},
            self.key,
            algorithm="RS256",
        )

    async def request(
        self,
        model: type[T],
        path: str,
        *,
        token: str = "",
        form: dict[str, str] | None = None,
        post: bool = False,
    ) -> T:
        headers = {"Accept": "application/json"}
        if form is None:
            url = "https://api.github.com" + path
            headers.update(
                {
                    "Authorization": "Bearer " + token,
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
            )
        else:
            url = "https://github.com/login/oauth/access_token"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(10, connect=4),
                transport=self.transport,
                trust_env=False,
            ) as client:
                response = await client.request(
                    "POST" if post or form else "GET", url, headers=headers, data=form
                )
            if response.status_code in (404, 410) and path.startswith(
                "/app/installations/"
            ):
                raise InstallationUnavailable()
            error = response_error(response)
            if error:
                raise error
            if form and "refresh_token" in form and b'"error"' in response.content:
                raise Reauthorize()
            return model.model_validate_json(response.content)
        except httpx.HTTPError:
            raise Unavailable() from None
        except (ValidationError, UnicodeError):
            raise GitHubError() from None

    async def verify(self, installation: int) -> Installation:
        row: Installation = await self.request(
            Installation, f"/app/installations/{installation}", token=self.app_jwt()
        )
        if (
            row.id != installation
            or row.app_id != self.settings.app_id
            or row.suspended_at is not None
        ):
            raise InstallationUnavailable()
        return row

    async def authorize(
        self, code: str, verifier: str, target: int | None
    ) -> Connection | None:
        cfg = self.settings
        result: UserToken = await self.request(
            UserToken,
            "",
            form={
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret.get_secret_value(),
                "code": code,
                "redirect_uri": cfg.callback_url,
                "code_verifier": verifier,
            },
        )
        token = result.access_token.get_secret_value()
        if not re.fullmatch(r"[!-~]+", token):
            raise GitHubError()
        user: Identity = await self.request(Identity, "/user", token=token)
        if user.type != "User":
            raise GitHubError()
        # Never pick an arbitrary installation when the user has several.
        for page in range(1, 101):
            data: Page = await self.request(
                Page, f"/user/installations?per_page=100&page={page}", token=token
            )
            if target is None and data.total_count == 0 and not data.installations:
                return None
            if target is None and (
                data.total_count != 1 or len(data.installations) != 1
            ):
                raise GitHubError()
            for item in data.installations:
                if target is None or item.id == target:
                    if item.app_id != cfg.app_id or item.suspended_at is not None:
                        raise InstallationUnavailable()
                    await self.verify(item.id)
                    return Connection(user, item.id, result)
            if page * 100 >= data.total_count or not data.installations:
                break
        raise GitHubError()

    async def mint(self, installation: int) -> InstallationToken:
        value: InstallationToken = await self.request(
            InstallationToken,
            f"/app/installations/{installation}/access_tokens",
            token=self.app_jwt(),
            post=True,
        )
        if (
            not value.token.get_secret_value().strip()
            or value.expires_at <= datetime.now(UTC) + timedelta(seconds=60)
        ):
            raise GitHubError()
        return value
