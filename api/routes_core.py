"""Authenticated per-user core API routes (chat, voice chat, dashboard, tasks, approvals, ambient)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from typing import Any, Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from api.auth import get_current_user, get_db, require_roles
from api.routes_auth import serialize_user_public
from core.logger import jarvis_logger
from core.orchestrator import JarvisOrchestrator
from memory.database import DatabaseManager

router = APIRouter(tags=["core"])

MAX_VOICE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

ALLOWED_AUDIO_MIMES: dict[str, str] = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".m4a",
    "audio/flac": ".flac",
}
ALLOWED_AUDIO_EXTS = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".flac"}


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    request_voice_reply: bool = False


class ApprovalResolveRequest(BaseModel):
    approved: bool


class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=2000)
    priority: int = Field(default=3, ge=1, le=5)
    due_at: datetime | None = None


class TaskStatusUpdateRequest(BaseModel):
    status: Literal["pending", "in_progress", "completed", "cancelled"]


def serialize_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convert any datetime fields in a DB row dict into ISO-8601 strings."""
    out: dict[str, Any] = {}
    for key, val in record.items():
        if isinstance(val, datetime):
            out[key] = val.isoformat()
        else:
            out[key] = val
    return out


def _serialize_approval(req_obj: Any) -> dict[str, Any]:
    return {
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


def _is_device_active(state_json: dict[str, Any] | None) -> bool:
    st = state_json or {}
    if isinstance(st.get("power"), str):
        return st["power"].strip().lower() == "on"
    if isinstance(st.get("power"), bool):
        return st["power"]
    if isinstance(st.get("on"), bool):
        return st["on"]
    if isinstance(st.get("active"), bool):
        return st["active"]
    if isinstance(st.get("occupied"), bool):
        return st["occupied"]
    if isinstance(st.get("locked"), bool):
        return not st["locked"]
    return bool(st.get("state"))


def get_orchestrator(request: Request) -> JarvisOrchestrator:
    return request.app.state.orchestrator


@router.post("/api/chat")
async def web_chat(
    payload: ChatRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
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
        approval_payload = _serialize_approval(resp.approval_request)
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


@router.post("/api/chat/voice")
async def web_voice_chat(
    request: Request,
    file: UploadFile = File(...),
    prompt: str = Form(default=""),
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """
    Accept a multipart audio recording (<= 10 MB), transcribe temporarily via
    MultimodalProcessor (never storing audio inside the repo), route through
    JarvisOrchestrator (`channel='web'`), and return transcript + reply + approval state.
    """
    raw_filename = file.filename or ""
    suffix = Path(raw_filename).suffix.lower()
    raw_mime = (file.content_type or "").split(";", 1)[0].strip().lower()

    if raw_mime in ALLOWED_AUDIO_MIMES:
        ext = ALLOWED_AUDIO_MIMES[raw_mime]
    elif suffix in ALLOWED_AUDIO_EXTS:
        ext = suffix
    else:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported audio format. Upload WEBM, OGG, WAV, MP3, M4A, or FLAC.",
        )

    data = await file.read(MAX_VOICE_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded audio file is empty.",
        )
    if len(data) > MAX_VOICE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Audio upload exceeds the 10 MB size limit.",
        )

    uid = int(current_user["id"])
    tmp_path: Path | None = None
    used_fallback = False
    try:
        with tempfile.NamedTemporaryFile(prefix="jarvis_voice_", suffix=ext, delete=False) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)

        try:
            mm_res = await asyncio.to_thread(orchestrator.multimodal.process_audio, tmp_path)
            transcript = str(mm_res.extracted_text or "").strip()
            used_fallback = bool(mm_res.used_fallback)
            if not transcript:
                transcript = "[Voice note received — empty transcription fallback]"
                used_fallback = True
        except Exception as exc:
            jarvis_logger.bind(user_id=uid, error=str(exc)).warning(
                "Voice STT processing failed; returning graceful offline fallback transcript"
            )
            transcript = "[Voice note received — offline STT fallback]"
            used_fallback = True
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    clean_prompt = (prompt or "").strip()
    message_for_brain = f"{clean_prompt}\n{transcript}".strip() if clean_prompt else transcript
    resp = await asyncio.to_thread(
        orchestrator.handle_message,
        user_id=uid,
        text=message_for_brain,
        channel="web",
    )

    approval_payload: dict[str, Any] | None = None
    if resp.requires_approval and resp.approval_request is not None:
        approval_payload = _serialize_approval(resp.approval_request)
        sio = getattr(request.app.state, "sio", None)
        if sio is not None:
            await sio.emit("approval_required", approval_payload, room=f"user:{uid}")

    return {
        "user_id": uid,
        "channel": "web",
        "transcript": transcript,
        "used_fallback": used_fallback,
        "response": resp.reply,
        "reply": resp.reply,
        "tier": resp.tier,
        "requires_approval": resp.requires_approval,
        "pending_approval": approval_payload,
        "approval_request": approval_payload,
    }


@router.get("/api/dashboard/overview")
def dashboard_overview(
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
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
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Return tasks strictly belonging to the authenticated user."""
    uid = int(current_user["id"])
    return {
        "user_id": uid,
        "tasks": [serialize_record(t) for t in orchestrator.memory.list_tasks(uid)],
    }


@router.post("/api/tasks", status_code=status.HTTP_201_CREATED)
def create_my_task(
    payload: TaskCreateRequest,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Create a private task strictly scoped to the authenticated user."""
    uid = int(current_user["id"])
    task = orchestrator.memory.add_task(
        user_id=uid,
        title=payload.title.strip(),
        description=payload.description.strip(),
        priority=payload.priority,
        due_at=payload.due_at,
    )
    return {"task": serialize_record(task)}


@router.patch("/api/tasks/{task_id}/status")
def update_my_task_status(
    task_id: int,
    payload: TaskStatusUpdateRequest,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Update status on a task strictly owned by the authenticated user."""
    uid = int(current_user["id"])
    updated = orchestrator.memory.update_task_status(
        user_id=uid,
        task_id=task_id,
        status=payload.status,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task {task_id} not found",
        )
    return {"task": serialize_record(updated)}


@router.get("/api/users/{target_user_id}/tasks")
def list_user_tasks_scoped(
    target_user_id: int,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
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
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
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


@router.get("/api/system/ambient")
def get_ambient_snapshot(
    _current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: JarvisOrchestrator = Depends(get_orchestrator),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Minimal non-sensitive standby snapshot accessible to all authenticated roles (including `kiosk`).
    Exposes ONLY server time, aggregate device counts, pinned shared board titles, and the
    latest lock/door event summary — zero private tasks, chats, or connection configs.
    """
    devices = db.list_iot_devices(include_connection_config=False)
    by_category: dict[str, int] = {}
    online_count = 0
    active_count = 0
    for dev in devices:
        cat = str(dev.get("category") or "other")
        by_category[cat] = by_category.get(cat, 0) + 1
        if dev.get("is_online"):
            online_count += 1
        if _is_device_active(dev.get("state_json")):
            active_count += 1

    board_items = orchestrator.board.list_items(status="active")[:6]
    pinned_board_items = [
        {
            "id": int(item["id"]),
            "item_type": item.get("item_type"),
            "title": item.get("title"),
            "event_at": (
                item["event_at"].isoformat()
                if isinstance(item.get("event_at"), datetime)
                else item.get("event_at")
            ),
        }
        for item in board_items
    ]

    recent_events = db.list_household_events(limit=25)
    lock_event_raw: dict[str, Any] | None = None
    for ev in recent_events:
        haystack = f"{ev.get('event_type', '')} {ev.get('title', '')} {ev.get('package_name', '')}".lower()
        if "lock" in haystack or "door" in haystack:
            lock_event_raw = ev
            break
    if lock_event_raw is None and recent_events:
        lock_event_raw = recent_events[0]

    latest_lock_event = None
    if lock_event_raw is not None:
        created_val = lock_event_raw.get("created_at")
        latest_lock_event = {
            "id": int(lock_event_raw["id"]),
            "title": lock_event_raw.get("title"),
            "body": lock_event_raw.get("body"),
            "event_type": lock_event_raw.get("event_type"),
            "source_app": lock_event_raw.get("source_app"),
            "created_at": created_val.isoformat() if isinstance(created_val, datetime) else created_val,
        }

    return {
        "server_time": datetime.now(timezone.utc).isoformat(),
        "devices_summary": {
            "total": len(devices),
            "online": online_count,
            "active": active_count,
            "by_category": by_category,
        },
        "pinned_board_items": pinned_board_items,
        "latest_lock_event": latest_lock_event,
    }
