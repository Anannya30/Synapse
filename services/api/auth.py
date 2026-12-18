import logging
from json import JSONDecodeError
from uuid import UUID

import jwt
from fastapi import Header, HTTPException
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError

from packages.shared.config import config

logger = logging.getLogger(__name__)

_jwks_client: PyJWKClient | None = None


def _get_jwks_client() -> PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        if not config.SUPABASE_URL:
            raise HTTPException(
                status_code=503, detail="Auth is not configured on the server"
            )
        jwks_url = f"{config.SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json"
        _jwks_client = PyJWKClient(jwks_url, timeout=5)
    return _jwks_client


def require_user(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or malformed authorization header"
        )

    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(
            status_code=401, detail="Missing or malformed authorization header"
        )

    try:
        if jwt.get_unverified_header(token).get("alg") != "ES256":
            raise jwt.InvalidTokenError()
        jwks_client = _get_jwks_client()
        issuer = (config.SUPABASE_URL or "").rstrip("/") + "/auth/v1"
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256"],
            audience="authenticated",
            issuer=issuer,
            options={"require": ["exp", "iss", "sub", "role", "aud"]},
        )
    except (PyJWKClientConnectionError, jwt.exceptions.PyJWKSetError, JSONDecodeError):
        logger.warning("Could not reach Supabase JWKS endpoint")
        raise HTTPException(
            status_code=503,
            detail="Authentication service temporarily unavailable",
        )
    except (jwt.InvalidTokenError, PyJWKClientError, TypeError, OverflowError):
        logger.warning("Token rejected")
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = payload.get("sub")
    try:
        if (
            not isinstance(user_id, str)
            or str(UUID(user_id)) != user_id
            or payload["role"] != "authenticated"
            or payload.get("is_anonymous", False) is not False
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return user_id
