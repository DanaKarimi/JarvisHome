"""Authentication and admin user-management endpoints for Jarvis Web API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field
from api.auth import (
    create_access_token,
    get_current_user,
    get_db,
    hash_password,
    require_admin,
    verify_password,
)
from memory.database import DatabaseManager

router = APIRouter(tags=["auth", "admin"])


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    password: str = Field(..., min_length=8, max_length=72)
    display_name: str | None = Field(default=None, max_length=120)
    persona: dict[str, Any] | None = None


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=72)


class ApprovalUpdateRequest(BaseModel):
    is_approved: bool = True


class RoleUpdateRequest(BaseModel):
    role: Literal["admin", "member", "kiosk"]


def serialize_user_public(user: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe user profile without any credential hashes."""
    created_at = user.get("created_at")
    return {
        "id": user["id"],
        "username": user.get("username"),
        "display_name": user.get("display_name"),
        "role": user.get("role", "member"),
        "is_approved": bool(user.get("is_approved", False)),
        "persona": user.get("persona") or {},
        "telegram_id": user.get("telegram_id"),
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else created_at,
    }


@router.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register_user(
    payload: RegisterRequest,
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Open, flexible registration without any user cap.
    If zero approved admins exist yet, bootstraps the first user as admin (`is_approved=True`);
    all subsequent registrations default to `role='member', is_approved=False`.
    """
    pw_hash = hash_password(payload.password)
    display_name = (payload.display_name or payload.username).strip()
    try:
        created = db.register_web_user(
            username=payload.username,
            password_hash=pw_hash,
            display_name=display_name,
            persona=payload.persona,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return {"user": serialize_user_public(created)}


@router.post("/api/auth/login", status_code=status.HTTP_200_OK)
def login_user(
    payload: LoginRequest,
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Authenticate an approved user and return a signed JWT access token."""
    user = db.get_user_with_password_by_username(payload.username)
    if not user or not verify_password(payload.password, user.get("password_hash")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if not user.get("is_approved", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is pending admin approval",
        )

    token = create_access_token(
        user_id=int(user["id"]),
        username=str(user["username"] or ""),
        role=str(user.get("role") or "member"),
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_user_public(user),
    }


@router.get("/api/auth/me")
def get_me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Return the authenticated user's profile."""
    return {"user": serialize_user_public(current_user)}


@router.get("/api/admin/users")
def admin_list_users(
    _admin: dict[str, Any] = Depends(require_admin),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """List all registered household/web users (admin only)."""
    users = [serialize_user_public(u) for u in db.list_users()]
    return {"users": users}


@router.post("/api/admin/users/{user_id}/approve")
def admin_approve_user(
    user_id: int,
    payload: ApprovalUpdateRequest | None = Body(default=None),
    _admin: dict[str, Any] = Depends(require_admin),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Approve (or revoke approval for) a registered user (admin only)."""
    approved_flag = True if payload is None else bool(payload.is_approved)
    updated = db.set_user_approval(target_user_id=user_id, is_approved=approved_flag)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found")
    return {"user": serialize_user_public(updated)}


@router.patch("/api/admin/users/{user_id}/role")
def admin_update_user_role(
    user_id: int,
    payload: RoleUpdateRequest,
    _admin: dict[str, Any] = Depends(require_admin),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Update a user's role (`admin`, `member`, `kiosk`) (admin only)."""
    try:
        updated = db.set_user_role(target_user_id=user_id, role=payload.role)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found")
    return {"user": serialize_user_public(updated)}
