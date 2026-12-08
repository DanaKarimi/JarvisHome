"""Authenticated per-user core API routes (chat, dashboard overview, tasks, approvals)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from api.auth import get_current_user, get_db
from api.routes_auth import serialize_user_public
from core.orchestrator import JarvisOrchestrator
from memory.database import DatabaseManager

router = APIRouter(tags=["core"])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    request_voice_reply: bool = False


class ApprovalResolveRequest(BaseModel):
    approved: bool


def serialize_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convert any datetime fields in a DB row dict into ISO-8601 strings."""
    out: dict[str, Any] = {}
    for key, val in record.items():
        if isinstance(val, datetime):
            out[key] = val.isoformat()
        else:
            out[key] = val
    return out


def get_orchestrator(request: Request) -> JarvisOrchestrator:
    return request.app.state.orchestrator


@router.post("/api/chat")
async def web_chat(
    payload: ChatRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """
    Send a user message through JarvisOrchestrator with `channel='web'`
    so BrainRouter routes human chat strictly to the Online LLM.
    """
    uid = int(current_user["id"])
    resp = await asyncio.to_thread(
        orchestrator.handle_message,
        user_id=uid,
        text=payload.message,
        channel="web",
        request_voice_reply=payload.request_voice_reply,
    )

    approval_payload: dict[str, Any] | None = None
    if resp.requires_approval and resp.approval_request is not None:
        req_obj = resp.approval_request
        approval_payload = {
            "id": req_obj.id,
            "user_id": req_obj.user_id,
            "action": req_obj.action,
            "reason": req_obj.reason,
            "status": req_obj.status,
            "created_at": (
                req_obj.created_at.isoformat()
                if isinstance(req_obj.created_at, datetime)
                else req_obj.created_at
            ),
        }
        sio = getattr(request.app.state, "sio", None)
        if sio is not None:
            await sio.emit("approval_required", approval_payload, room=f"user:{uid}")

    return {
        "user_id": uid,
        "channel": "web",
        "reply": resp.reply,
        "tier": resp.tier,
        "requires_approval": resp.requires_approval,
        "approval_request": approval_payload,
        "voice_reply_path": resp.voice_reply_path,
    }


@router.get("/api/dashboard/overview")
def dashboard_overview(
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Return the current user's isolated tasks & pending RED-light approvals,
    plus shared FamilyBoard items and recent household_events.
    """
    uid = int(current_user["id"])
    tasks = [serialize_record(t) for t in orchestrator.memory.list_tasks(uid)]
    family_board = [serialize_record(item) for item in orchestrator.board.list_items(status="active")]
    pending_approvals = [
        serialize_record(req)
        for req in db.get_approval_requests(user_id=uid, status="pending")
    ]
    household_events = [serialize_record(ev) for ev in db.list_household_events(limit=25)]

    return {
        "user": serialize_user_public(current_user),
        "tasks": tasks,
        "family_board": family_board,
        "pending_approvals": pending_approvals,
        "household_events": household_events,
    }


@router.get("/api/tasks")
def list_my_tasks(
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Return tasks strictly belonging to the authenticated user."""
    uid = int(current_user["id"])
    return {
        "user_id": uid,
        "tasks": [serialize_record(t) for t in orchestrator.memory.list_tasks(uid)],
    }


@router.get("/api/users/{target_user_id}/tasks")
def list_user_tasks_scoped(
    target_user_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Strict cross-user guard: blocks reading any other user's tasks."""
    uid = int(current_user["id"])
    if target_user_id != uid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: cannot view another user's private tasks",
        )
    return {
        "user_id": uid,
        "tasks": [serialize_record(t) for t in orchestrator.memory.list_tasks(uid)],
    }


@router.post("/api/approvals/{approval_id}/resolve")
def resolve_user_approval(
    approval_id: int,
    payload: ApprovalResolveRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Approve or reject a pending RED-light approval owned by current_user."""
    uid = int(current_user["id"])
    try:
        return orchestrator.resolve_approval(
            user_id=uid,
            approval_id=approval_id,
            approved=payload.approved,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
