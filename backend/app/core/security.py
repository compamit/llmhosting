from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import Settings


class Unauthenticated(Exception):
    pass


class WorkspaceNotFound(Exception):
    pass


class Forbidden(Exception):
    pass


class Role(IntEnum):
    reader = 1
    contributor = 2
    admin = 3


class WorkspacePolicy:
    async def require(
        self, db: AsyncConnection, user_id: UUID, workspace_id: UUID, minimum: Role,
        *, include_deleting: bool = False,
    ) -> Role:
        result = await db.execute(
            text("""SELECT m.role FROM workspace_members m
                    JOIN users u ON u.id = m.user_id AND u.is_active
                    JOIN workspaces w ON w.id = m.workspace_id
                    WHERE m.workspace_id = :workspace AND m.user_id = :user_id
                      AND (NOT w.deletion_pending OR :include_deleting)"""),
            {"workspace": workspace_id, "user_id": user_id, "include_deleting": include_deleting},
        )
        role_name = result.scalar_one_or_none()
        if role_name is None:
            raise WorkspaceNotFound
        role = Role[role_name]
        if role < minimum:
            raise Forbidden
        return role


password_hasher = PasswordHasher()


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, ValueError):
        return False


@dataclass(frozen=True)
class TokenClaims:
    user_id: UUID
    session_id: UUID
    token_id: UUID


def issue_token(
    settings: Settings, user_id: UUID, session_id: UUID, kind: str, expires_at: datetime,
    token_id: UUID | None = None,
) -> str:
    return jwt.encode(
        {
            "sub": str(user_id),
            "sid": str(session_id),
            "jti": str(token_id or uuid4()),
            "kind": kind,
            "iat": datetime.now(timezone.utc),
            "exp": expires_at,
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


def read_token(settings: Settings, token: str | None, kind: str) -> TokenClaims:
    if not token:
        raise Unauthenticated
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "iat", "sub", "sid", "jti", "kind", "iss", "aud"]},
        )
        if claims["kind"] != kind:
            raise Unauthenticated
        return TokenClaims(UUID(claims["sub"]), UUID(claims["sid"]), UUID(claims["jti"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise Unauthenticated from None


async def active_user(db: AsyncConnection, claims: TokenClaims) -> UUID:
    result = await db.execute(
        text("""SELECT s.user_id FROM auth_sessions s
                JOIN users u ON u.id = s.user_id AND u.is_active
                WHERE s.id = :sid AND s.user_id = :uid
                  AND s.revoked_at IS NULL AND s.expires_at > now()"""),
        {"sid": claims.session_id, "uid": claims.user_id},
    )
    user_id = result.scalar_one_or_none()
    if user_id is None:
        raise Unauthenticated
    return user_id


def access_expiry(settings: Settings, session_expiry: datetime) -> datetime:
    return min(session_expiry, datetime.now(timezone.utc) + timedelta(seconds=settings.access_token_seconds))
