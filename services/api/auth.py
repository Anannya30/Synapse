import jwt
from jwt import PyJWKClient , PyJWKClientError , PyJWKClientConnectionError
from fastapi import Header, HTTPException
from packages.shared.config import config
import logging

logger = logging.getLogger(__name__)
#jwt secret key = header + payload + signature

_jwks_client: PyJWKClient | None = None #PyJWKClient --> caches the private key using the public key in ES256
def _get_jwks_client() -> PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        if config.SUPABASE_URL is None:
            raise HTTPException(status_code=500, detail="Auth is not configured on the server")
        jwks_url = f"{config.SUPABASE_URL}/auth/v1/.well-known/jwks.json"
        _jwks_client = PyJWKClient(jwks_url , timeout=5)
    return _jwks_client


def require_user(authorization: str = Header(default=None))->str: #... means header is required 
    if not authorization or not  authorization.startswith("Bearer "):
        raise HTTPException(status_code=401 , detail="Missing or malformed authorization header")
    
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing or malformed authorization header")

    try:
        jwks_client = _get_jwks_client()
        signing_key = jwks_client.get_signing_key_from_jwt(token)#token's header contains a key id naming which public key signed it thus key id fetched the matching public key
        payload = jwt.decode(#verifies the signature using public key and extracts payload
            token,
            signing_key.key,
            algorithms=["ES256"],
            audience="authenticated",
        )
    except PyJWKClientConnectionError:
        logger.exception("Could not reach Supabase JWKS endpoint")
        raise HTTPException(
            status_code=503,
            detail="Authentication service temporarily unavailable",
        )
    except (jwt.InvalidTokenError, PyJWKClientError):
        logger.warning("Token rejected", exc_info=True)
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Token missing user id")

    return user_id