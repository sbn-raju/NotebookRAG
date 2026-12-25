"""Accounts and sign-in.

The access token is short-lived and sent in the response body; the frontend
keeps it in memory. The refresh token is an httpOnly cookie that JavaScript
can't read. It works once: each refresh replaces it. Valid refresh tokens are
listed in Redis, so signing out revokes one immediately.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from bson import ObjectId
from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status
from pydantic import AfterValidator, BaseModel, EmailStr, Field, StringConstraints
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from src.api.deps import CurrentUser, rate_limit
from src.core.config import get_settings
from src.core.security import create_token, hash_password, read_token, verify_password
from src.db.mongo import get_db
from src.services.redis_client import get_redis

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE = "refresh_token"
COOKIE_PATH = "/api/v1/auth"  # not sent with any other request

Email = Annotated[EmailStr, AfterValidator(str.lower)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NewPassword = Annotated[str, Field(min_length=8, max_length=128)]
Password = Annotated[str, Field(max_length=128)]
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE)]


class SignupRequest(BaseModel):
    name: Name
    email: Email
    password: NewPassword


class LoginRequest(BaseModel):
    email: Email
    password: Password


class ProfileUpdate(BaseModel):
    name: Name


class PasswordChange(BaseModel):
    current_password: Password
    new_password: NewPassword


class UserOut(BaseModel):
    id: str
    email: str
    name: str


class AuthResponse(BaseModel):
    access_token: str
    user: UserOut


def user_out(user: dict[str, Any]) -> UserOut:
    return UserOut(id=str(user["_id"]), email=user["email"], name=user["name"])


def _session_key(user_id: str, token_id: str) -> str:
    return f"session:{user_id}:{token_id}"


def _storage_down(e: RedisError) -> HTTPException:
    logger.error("Session storage is not available: %r", e)
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in is not available right now. Try again.")


async def _sign_in(user: dict[str, Any], response: Response) -> AuthResponse:
    s = get_settings()
    refresh_ttl = timedelta(days=s.jwt_refresh_ttl_days)
    refresh, token_id = create_token(user, "refresh", refresh_ttl)
    try:
        await get_redis().set(_session_key(str(user["_id"]), token_id), "1", ex=refresh_ttl)
    except RedisError as e:
        raise _storage_down(e) from e
    # SameSite=Lax: other sites can't trigger a refresh. The frontend and the
    # API must therefore share a site (app.example.com + api.example.com is fine).
    response.set_cookie(COOKIE, refresh, max_age=int(refresh_ttl.total_seconds()), path=COOKIE_PATH,
                        httponly=True, samesite="lax", secure=s.is_production)
    access, _ = create_token(user, "access", timedelta(minutes=s.jwt_access_ttl_min))
    return AuthResponse(access_token=access, user=user_out(user))


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest, request: Request, response: Response) -> AuthResponse:
    await rate_limit("signup", _client_ip(request), limit=20, window_s=3600)
    user = {
        "_id": ObjectId(),
        "email": body.email,
        "name": body.name,
        "password_hash": await hash_password(body.password),
        "token_version": 0,
        "created_at": datetime.now(UTC),
    }
    try:
        await get_db().users.insert_one(user)
    except DuplicateKeyError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists") from e
    return await _sign_in(user, response)


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response) -> AuthResponse:
    ip = _client_ip(request)
    await rate_limit("login-ip", ip, limit=100, window_s=900)
    await rate_limit("login", f"{ip}:{body.email}", limit=10, window_s=900)
    user = await get_db().users.find_one({"email": body.email})
    if not await verify_password(body.password, user and user["password_hash"]):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    return await _sign_in(user, response)


@router.post("/refresh")
async def refresh(response: Response, cookie: RefreshCookie = None) -> AuthResponse:
    token = read_token(cookie, "refresh") if cookie else None
    try:
        # GETDEL makes the token single-use even with simultaneous requests.
        valid = token and await get_redis().getdel(_session_key(token.user_id, token.id))
    except RedisError as e:
        raise _storage_down(e) from e
    user = await get_db().users.find_one({"_id": ObjectId(token.user_id)}) if valid else None
    if user is None or user["token_version"] != token.version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return await _sign_in(user, response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, cookie: RefreshCookie = None) -> None:
    token = read_token(cookie, "refresh") if cookie else None
    if token:
        try:
            await get_redis().delete(_session_key(token.user_id, token.id))
        except RedisError as e:
            raise _storage_down(e) from e
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return user_out(user)


@router.patch("/me")
async def update_me(body: ProfileUpdate, user: CurrentUser) -> UserOut:
    await get_db().users.update_one({"_id": user["_id"]}, {"$set": {"name": body.name}})
    return user_out({**user, "name": body.name})


@router.post("/password")
async def change_password(body: PasswordChange, user: CurrentUser, response: Response) -> AuthResponse:
    """Changes the password and signs out every other device."""
    await rate_limit("password", str(user["_id"]), limit=10, window_s=900)
    if not await verify_password(body.current_password, user["password_hash"]):
        # Not 401: the frontend would take that as an expired sign-in.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The current password is wrong")
    updated = await get_db().users.find_one_and_update(
        {"_id": user["_id"]},
        {"$set": {"password_hash": await hash_password(body.new_password)}, "$inc": {"token_version": 1}},
        return_document=ReturnDocument.AFTER,
    )
    return await _sign_in(updated, response)
