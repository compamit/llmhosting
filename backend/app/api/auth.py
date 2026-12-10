import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.core.security import (
    Unauthenticated, access_expiry, issue_token, password_hasher, read_token, verify_password,
)


router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
ACCESS_COOKIE = "architect_access"
REFRESH_COOKIE = "architect_refresh"
REFRESH_PATH = "/api/v1/auth"
dummy_hash = password_hasher.hash(secrets.token_urlsafe(32))


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=1, max_length=256)


class RegistrationInput(LoginInput):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=15, max_length=256)


def set_cookies(response, settings, user_id, session_id, refresh_id, expires_at) -> None:
    cookie = {"httponly": True, "secure": settings.cookie_secure, "samesite": "lax"}
    access_end = access_expiry(settings, expires_at)
    response.set_cookie(
        ACCESS_COOKIE, issue_token(settings, user_id, session_id, "access", access_end),
        expires=access_end, **cookie,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        issue_token(settings, user_id, session_id, "refresh", expires_at, refresh_id),
        expires=expires_at, path=REFRESH_PATH, **cookie,
    )
    response.headers["Cache-Control"] = "no-store"


@router.post("/register", status_code=201)
async def register(payload: RegistrationInput, request: Request):
    hashed = await run_in_threadpool(password_hasher.hash, payload.password)
    try:
        async with request.app.state.db.begin() as db:
            user_id = await db.scalar(
                text("""INSERT INTO users (username, email, password_hash)
                        VALUES (:username, :email, :hashed) RETURNING id"""),
                {"username": payload.username.lower(), "email": payload.email.lower(), "hashed": hashed},
            )
    except IntegrityError:
        raise HTTPException(409, "Account already exists") from None
    return {"id": user_id}


@router.post("/login")
async def login(payload: LoginInput, request: Request, response: Response):
    settings = request.app.state.settings
    async with request.app.state.db.connect() as db:
        result = await db.execute(
            text("SELECT id, password_hash FROM users WHERE username = :username AND is_active"),
            {"username": payload.username.lower()},
        )
        user = result.one_or_none()
    hashed = user.password_hash if user is not None else None
    verified = await run_in_threadpool(verify_password, hashed or dummy_hash, payload.password)
    if not verified or not hashed:
        raise HTTPException(401, "Invalid credentials")
    session_id, refresh_id = uuid4(), uuid4()
    expiry = datetime.now(timezone.utc) + timedelta(seconds=settings.refresh_token_seconds)
    async with request.app.state.db.begin() as db:
        await db.execute(
            text("""INSERT INTO auth_sessions (id, user_id, refresh_token_id, expires_at)
                    VALUES (:sid, :uid, :rid, :expiry)"""),
            {"sid": session_id, "uid": user.id, "rid": refresh_id, "expiry": expiry},
        )
    set_cookies(response, settings, user.id, session_id, refresh_id, expiry)
    return {"id": user.id}


@router.post("/refresh")
async def refresh(request: Request, response: Response):
    settings = request.app.state.settings
    claims = read_token(settings, request.cookies.get(REFRESH_COOKIE), "refresh")
    new_id = uuid4()
    async with request.app.state.db.begin() as db:
        expiry = await db.scalar(
            text("""UPDATE auth_sessions s SET refresh_token_id = :new_id
                    FROM users u WHERE u.id = s.user_id AND u.is_active
                      AND s.id = :sid AND s.user_id = :uid AND s.refresh_token_id = :old_id
                      AND s.revoked_at IS NULL AND s.expires_at > now()
                    RETURNING s.expires_at"""),
            {"new_id": new_id, "sid": claims.session_id, "uid": claims.user_id, "old_id": claims.token_id},
        )
    if expiry is None:
        raise Unauthenticated
    set_cookies(response, settings, claims.user_id, claims.session_id, new_id, expiry)
    return {"id": claims.user_id}


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    settings = request.app.state.settings
    for cookie, kind in ((REFRESH_COOKIE, "refresh"), (ACCESS_COOKIE, "access")):
        try:
            claims = read_token(settings, request.cookies.get(cookie), kind)
        except Unauthenticated:
            continue
        async with request.app.state.db.begin() as db:
            await db.execute(
                text("""UPDATE auth_sessions SET revoked_at = now()
                        WHERE id = :sid AND user_id = :uid AND revoked_at IS NULL"""),
                {"sid": claims.session_id, "uid": claims.user_id},
            )
        break
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(ACCESS_COOKIE, secure=settings.cookie_secure, httponly=True)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH, secure=settings.cookie_secure, httponly=True)
    return response
