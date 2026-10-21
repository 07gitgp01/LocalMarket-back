"""Hachage des mots de passe (Argon2id) et jetons JWT (access + refresh)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import settings
from app.core.exceptions import UnauthorizedError

_hasher = PasswordHasher()

TokenType = Literal["access", "refresh", "reset"]

_LIFETIMES = {
    "access": lambda: timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    "refresh": lambda: timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    "reset": lambda: timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_token(
    subject: int, token_type: TokenType, claims: dict[str, Any] | None = None, *, jti: str | None = None
) -> str:
    """Le type est vérifié au décodage : un jeton de reset ou de refresh n'ouvre jamais l'API."""
    now = datetime.now(UTC)
    payload = {
        **(claims or {}),
        "sub": str(subject),
        "type": token_type,
        "iat": now,
        "exp": now + _LIFETIMES[token_type](),
        "jti": jti or uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Session expirée", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Jeton invalide", code="token_invalid") from exc
    if payload.get("type") != expected_type:
        raise UnauthorizedError("Type de jeton invalide", code="token_invalid")
    return payload
