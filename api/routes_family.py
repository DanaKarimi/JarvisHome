"""Authenticated endpoints for Shared Family Board, safe member listing, and Agent-to-Agent Relay."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from api.auth import get_current_user, get_db, require_roles
from api.routes_core import serialize_record
from family.handshake import AgentHandshakeManager
from family.shared_board import SharedFamilyBoard
from memory.database import DatabaseManager

router = APIRouter(tags=["family"])


class FamilyBoardCreateRequest(BaseModel):
    item_type: Literal["event", "shopping", "announcement", "presence"] = "announcement"
    title: str = Field(..., min_length=1, max_length=255)
    details: dict[str, Any] = Field(default_factory=dict)
    event_at: datetime | str | None = None


class FamilyRelayRequest(BaseModel):
    to_user_id: int = Field(..., gt=0)
    intent: str = Field(default="household_coordination", min_length=1, max_length=100)
    message: str = Field(..., min_length=1, max_length=2000)
    priority: Literal["low", "normal", "urgent"] = "normal"


class FamilyRelayRespondRequest(BaseModel):
    reply_text: str = Field(..., min_length=1, max_length=2000)


def get_family_board(request: Request) -> SharedFamilyBoard:
    return request.app.state.orchestrator.board


def get_handshake_manager(request: Request) -> AgentHandshakeManager:
    return request.app.state.handshake_manager


@router.get("/api/family/board")
def list_family_board(
    item_type: str | None = Query(default=None),
    status_filter: str | None = Query(default="active", alias="status"),
    _current_user: dict[str, Any] = Depends(get_current_user),
    board: SharedFamilyBoard = Depends(get_family_board),
) -> dict[str, Any]:
    """List SharedFamilyBoard items (readable by admin, member, and kiosk roles)."""
    try:
        items = board.list_items(item_type=item_type, status=status_filter)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"items": [serialize_record(i) for i in items]}


@router.post("/api/family/board", status_code=status.HTTP_201_CREATED)
async def create_family_board_item(
    payload: FamilyBoardCreateRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    board: SharedFamilyBoard = Depends(get_family_board),
) -> dict[str, Any]:
    """Create a new SharedFamilyBoard item and broadcast `family_board_updated` to household."""
    uid = int(current_user["id"])
    try:
        created = board.add_item(
            user_id=uid,
            item_type=payload.item_type,
            title=payload.title.strip(),
            details=payload.details,
            event_at=payload.event_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    serialized = serialize_record(created)
    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit(
            "family_board_updated",
            {"action": "created", "item": serialized},
            room="household",
        )
    return {"item": serialized}


@router.delete("/api/family/board/{item_id}")
async def delete_family_board_item(
    item_id: int,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    board: SharedFamilyBoard = Depends(get_family_board),
) -> dict[str, Any]:
    """Cancel/remove a SharedFamilyBoard item and broadcast `family_board_updated` to household."""
    uid = int(current_user["id"])
    updated = board.update_status(user_id=uid, item_id=item_id, status="cancelled")
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Family board item {item_id} not found",
        )

    serialized = serialize_record(updated)
    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit(
            "family_board_updated",
            {"action": "deleted", "item_id": item_id, "item": serialized},
            room="household",
        )
    return {"deleted": True, "item": serialized}


@router.get("/api/family/members")
def list_family_members_public(
    _current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Return ONLY safe public profiles of approved household members."""
    members = []
    for u in db.list_users():
        if not u.get("is_approved", False):
            continue
        members.append(
            {
                "id": int(u["id"]),
                "username": u.get("username"),
                "display_name": u.get("display_name") or u.get("username"),
                "role": u.get("role", "member"),
            }
        )
    return {"members": members}


@router.get("/api/family/relays")
def list_my_family_relays(
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    handshake_manager: AgentHandshakeManager = Depends(get_handshake_manager),
) -> dict[str, Any]:
    """List agent-to-agent handshakes where the current user is sender or recipient."""
    uid = int(current_user["id"])
    rows = handshake_manager.get_handshakes_for_user(user_id=uid)
    return {"relays": [serialize_record(r) for r in rows]}


@router.post("/api/family/relay", status_code=status.HTTP_201_CREATED)
async def initiate_family_relay(
    payload: FamilyRelayRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    handshake_manager: AgentHandshakeManager = Depends(get_handshake_manager),
) -> dict[str, Any]:
    """
    Trigger an inter-agent coordination handshake via `AgentHandshakeManager`.
    Respects recipient DND settings and persona, and emits `agent_relay_update`
    strictly to the two involved users.
    """
    uid = int(current_user["id"])
    try:
        outcome = handshake_manager.initiate_handshake(
            from_user_id=uid,
            to_user_id=payload.to_user_id,
            intent=payload.intent.strip(),
            message=payload.message.strip(),
            priority=payload.priority,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    relay_payload = {
        "handshake": serialize_record(outcome["handshake"]),
        "delivery_status": outcome["delivery"]["status"],
        "delivery": serialize_record(outcome["delivery"]),
    }

    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit("agent_relay_update", relay_payload, room=f"user:{uid}")
        await sio.emit("agent_relay_update", relay_payload, room=f"user:{payload.to_user_id}")

    return relay_payload


@router.post("/api/family/relay/{handshake_id}/respond")
async def respond_family_relay(
    handshake_id: int,
    payload: FamilyRelayRespondRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    handshake_manager: AgentHandshakeManager = Depends(get_handshake_manager),
) -> dict[str, Any]:
    """Respond to an incoming handshake strictly as its designated recipient."""
    uid = int(current_user["id"])
    try:
        outcome = handshake_manager.respond_to_handshake(
            handshake_id=handshake_id,
            responder_user_id=uid,
            reply_text=payload.reply_text.strip(),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    handshake_ser = serialize_record(outcome["handshake"])
    delivery_status = outcome["reply_delivery"]["status"]
    relay_payload = {
        "handshake": handshake_ser,
        "delivery_status": delivery_status,
    }
    from_uid = int(outcome["handshake"]["from_user_id"])

    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit("agent_relay_update", relay_payload, room=f"user:{from_uid}")
        await sio.emit("agent_relay_update", relay_payload, room=f"user:{uid}")

    return relay_payload
