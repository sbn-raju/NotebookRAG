"""Shared request dependencies: who is calling, what they may touch, how often."""

import logging
from typing import Annotated, Any
from uuid import UUID

from bson import ObjectId
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError

from src.core.security import read_token
from src.db.mongo import get_db
from src.services.redis_client import get_redis

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


async def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> dict[str, Any]:
    """The signed-in user. Loaded on every request, so a password change signs
    out other devices at once instead of when their token expires."""
    token = read_token(credentials.credentials, "access") if credentials else None
    user = await get_db().users.find_one({"_id": ObjectId(token.user_id)}) if token else None
    if user is None or user["token_version"] != token.version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in", {"WWW-Authenticate": "Bearer"})
    return user


CurrentUser = Annotated[dict[str, Any], Depends(current_user)]


async def owned_session(session_id: UUID, user: CurrentUser) -> dict[str, Any]:
    """The session in the URL. Someone else's session looks like a missing one."""
    session = await get_db().sessions.find_one({"_id": str(session_id), "user_id": str(user["_id"])})
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return session


OwnedSession = Annotated[dict[str, Any], Depends(owned_session)]


async def rate_limit(scope: str, who: str, limit: int, window_s: int) -> None:
    """Allow `limit` calls per window. Lets calls through if Redis is down."""
    key = f"ratelimit:{scope}:{who}"
    try:
        async with get_redis().pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window_s, nx=True)
            count, _ = await pipe.execute()
    except RedisError:
        logger.warning("Rate limit check failed for %s", scope, exc_info=True)
        return
    if count > limit:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Wait a while and try again.")
