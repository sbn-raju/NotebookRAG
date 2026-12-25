"""Password hashing and signed tokens."""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from src.core.config import get_settings

ALGORITHM = "HS256"
TokenType = Literal["access", "refresh"]

_hasher = PasswordHasher()
# Checked when the email is unknown, so both cases take equally long.
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


# Argon2 is slow on purpose: keep it off the event loop.
async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password: str, password_hash: str | None) -> bool:
    def verify() -> bool:
        try:
            return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
        except (Argon2Error, InvalidHashError):
            return False

    return await asyncio.to_thread(verify)


@dataclass(frozen=True)
class Token:
    user_id: str
    version: int  # must equal the user's token_version; raising that revokes every token
    id: str


def _secret() -> str:
    return get_settings().jwt_secret.get_secret_value()


def create_token(user: dict[str, Any], type_: TokenType, ttl: timedelta) -> tuple[str, str]:
    """Returns (token, token ID)."""
    token_id = uuid.uuid4().hex
    claims = {"sub": str(user["_id"]), "ver": user["token_version"], "typ": type_, "jti": token_id,
              "exp": datetime.now(UTC) + ttl}
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), token_id


def read_token(token: str, type_: TokenType) -> Token | None:
    """None if the token is invalid, expired or of the other type."""
    try:
        claims = jwt.decode(token, _secret(), algorithms=[ALGORITHM],
                            options={"require": ["sub", "ver", "typ", "jti", "exp"]})
    except jwt.InvalidTokenError:
        return None
    if claims["typ"] != type_:
        return None
    return Token(user_id=claims["sub"], version=claims["ver"], id=claims["jti"])
