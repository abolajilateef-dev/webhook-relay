"""Auth dependency, HMAC verification, and credential generators."""

import hmac
import secrets
from hashlib import sha256

from fastapi import Header, HTTPException, status

from app.config import settings


def require_admin_token(authorization: str | None = Header(default=None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(provided, settings.admin_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid admin token",
        )


def verify_hmac_sha256(secret: str, body: bytes, header_signature: str | None) -> bool:
    if not header_signature:
        return False
    if header_signature.startswith("sha256="):
        header_signature = header_signature.removeprefix("sha256=")
    expected = hmac.new(secret.encode("utf-8"), body, sha256).hexdigest()
    return hmac.compare_digest(expected, header_signature)


def generate_api_key() -> str:
    return "ak_" + secrets.token_urlsafe(32)


def generate_secret() -> str:
    return "sk_" + secrets.token_urlsafe(32)
