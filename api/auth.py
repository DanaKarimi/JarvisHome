"""JWT and bcrypt authentication helpers with role guards for Jarvis Web API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any, Callable
import bcrypt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from config.settings import settings
from core.logger import jarvis_logger
from memory.database import DatabaseManager

VALID_ROLES = {"admin", "member", "kiosk"}
_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    if not plain_password or len(plain_password.encode("utf-8")) > 72:
        raise ValueError("Password must be between 1 and 72 bytes.")
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    pw_bytes = plain_password.encode("utf-8")
    if len(pw_bytes) > 72:
        return False
    try:
        return bcrypt.checkpw(pw_bytes, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _get_jwt_signing_key() -> bytes:
    """Return a >=32-byte HMAC signing key derived safely from settings.JWT_SECRET_KEY."""
    raw = (settings.JWT_SECRET_KEY or "CHANGE_ME_STRONG_RANDOM_SECRET").strip()
    raw_bytes = raw.encode("utf-8")
    if len(raw_bytes) < 32:
        return hashlib.sha256(raw_bytes).digest()
    return raw_bytes


def create_access_token(
    user_id: int,
    username: str,
    role: str,
    expires_minutes: int | None = None,
) -> str:
    """Create a signed HS256 JWT access token strictly scoped to user_id."""
    now = datetime.now(timezone.utc)
    ttl = int(expires_minutes if expires_minutes is not None else settings.JWT_EXPIRE_MINUTES)
    exp = now + timedelta(minutes=ttl)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, _get_jwt_signing_key(), algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an HS256 JWT access token."""
    try:
        payload = jwt.decode(
            token,
            _get_jwt_signing_key(),
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired authentication token: {exc}",
        ) from exc

    sub = payload.get("sub")
    if not sub or not str(sub).isdigit():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed authentication token subject",
        )
    return payload


def get_db(request: Request) -> DatabaseManager:
    """Retrieve the shared DatabaseManager from FastAPI application state."""
    return request.app.state.db


def authenticate_jwt_user(token: str, db: DatabaseManager) -> dict[str, Any]:
    """Validate a raw JWT string against PostgreSQL and return the approved user record."""
    payload = decode_access_token(token)
    uid = int(payload["sub"])
    user = db.get_user(uid)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists",
        )
    if not user.get("is_approved", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is pending admin approval",
        )
    return user


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> dict[str, Any]:
    """FastAPI dependency returning the authenticated, approved current user."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer authentication token",
        )
    db: DatabaseManager = request.app.state.db
    return authenticate_jwt_user(credentials.credentials, db)


def require_roles(*allowed_roles: str) -> Callable[..., dict[str, Any]]:
    """Dependency factory enforcing that current_user has one of the allowed roles."""
    allowed = {r.strip().lower() for r in allowed_roles}
    invalid = allowed - VALID_ROLES
    if invalid:
        raise ValueError(f"Invalid role(s) in guard: {sorted(invalid)}")

    def _role_guard(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        role = str(current_user.get("role") or "member").strip().lower()
        if role not in allowed:
            jarvis_logger.bind(
                user_id=current_user.get("id"),
                role=role,
                required=sorted(allowed),
            ).warning("Blocked unauthorized role access attempt")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role in {sorted(allowed)}",
            )
        return current_user

    return _role_guard


require_admin = require_roles("admin")
