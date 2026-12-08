"""Authenticated REST endpoints for IoT device management, control, and learned routines."""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from api.auth import get_current_user, get_db, require_admin, require_roles
from api.routes_core import serialize_record
from core.guardrails import GuardrailManager
from iot.manager import SmartHomeManager, _serialize_device
from iot.pattern_discovery import PatternDiscoveryEngine
from memory.database import DatabaseManager

router = APIRouter(tags=["iot"])


class IoTDeviceUpsertRequest(BaseModel):
    device_key: str = Field(..., min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_.-]+$")
    name: str = Field(..., min_length=1, max_length=150)
    room: str | None = Field(default=None, max_length=100)
    category: Literal["light", "switch", "tv", "lock", "climate", "presence_sensor"]
    driver_type: Literal["tuya_lan", "wifi_tv", "tablet_lock_bridge", "presence_hook"]
    autonomy_mode: Literal["autonomous", "observe_only"] = "autonomous"
    connection_config_json: dict[str, Any] = Field(default_factory=dict)
    state_json: dict[str, Any] = Field(default_factory=dict)
    is_online: bool = False


class IoTDeviceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    room: str | None = Field(default=None, max_length=100)
    clear_room: bool = False
    autonomy_mode: Literal["autonomous", "observe_only"] | None = None


class IoTControlRequest(BaseModel):
    desired_state: dict[str, Any]
    trigger_source: Literal["user", "jarvis_auto"] = "user"
    allow_observe_only_override: bool = False


class RoutineRespondRequest(BaseModel):
    decision: Literal["approve", "reject", "approved", "rejected"]


def get_smart_home(request: Request) -> SmartHomeManager:
    return request.app.state.smart_home


def get_pattern_engine(request: Request) -> PatternDiscoveryEngine:
    return request.app.state.pattern_engine


@router.get("/api/iot/devices")
def list_devices(
    room: str | None = Query(default=None),
    category: str | None = Query(default=None),
    _current_user: dict[str, Any] = Depends(get_current_user),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """List smart home devices (connection_config_json is strictly omitted)."""
    devices = db.list_iot_devices(room=room, category=category, include_connection_config=False)
    return {"devices": [_serialize_device(d) for d in devices]}


@router.post("/api/iot/devices", status_code=status.HTTP_201_CREATED)
def upsert_device(
    payload: IoTDeviceUpsertRequest,
    _admin: dict[str, Any] = Depends(require_admin),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Register or update an IoT device configuration (admin only)."""
    try:
        created = db.upsert_iot_device(
            device_key=payload.device_key,
            name=payload.name,
            room=payload.room,
            category=payload.category,
            driver_type=payload.driver_type,
            autonomy_mode=payload.autonomy_mode,
            connection_config_json=payload.connection_config_json,
            state_json=payload.state_json,
            is_online=payload.is_online,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"device": _serialize_device(created)}


@router.patch("/api/iot/devices/{device_key}")
def update_device_metadata(
    device_key: str,
    payload: IoTDeviceUpdateRequest,
    _user: dict[str, Any] = Depends(require_roles("admin", "member")),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Update a device's room, display name, or autonomy_mode (`autonomous` | `observe_only`)."""
    try:
        updated = db.update_iot_device_metadata(
            device_key=device_key,
            name=payload.name,
            room=payload.room,
            clear_room=payload.clear_room,
            autonomy_mode=payload.autonomy_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_key}' not found")
    return {"device": _serialize_device(updated)}


@router.post("/api/iot/devices/{device_key}/control")
async def control_device(
    device_key: str,
    payload: IoTControlRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    smart_home: SmartHomeManager = Depends(get_smart_home),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Control a smart home device.
    - Locks (`category == 'lock'`) ALWAYS trigger a Red-Light ApprovalRequest instead of direct actuation.
    - `observe_only` devices reject automated or non-overridden control with 409 Conflict.
    """
    uid = int(current_user["id"])
    device = db.get_iot_device(device_key, include_connection_config=False)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_key}' not found")

    if device.get("category") == "lock":
        guardrails = GuardrailManager(db_manager=db)
        action_str = f"iot_control:{device['device_key']}:{json.dumps(payload.desired_state, sort_keys=True)}"
        resp = guardrails.create_pending_approval(
            user_id=uid,
            action=action_str,
            reason="Sensitive smart lock actuation requires explicit Red-Light user approval.",
        )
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
            "status": "pending_approval",
            "requires_approval": True,
            "approval_request": approval_payload,
            "message": resp.message,
        }

    try:
        return await smart_home.control_device(
            device_key=device_key,
            desired_state=payload.desired_state,
            trigger_source=payload.trigger_source,
            allow_observe_only_override=payload.allow_observe_only_override,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/api/iot/routines")
def list_routines(
    status_filter: str | None = Query(default=None, alias="status"),
    _current_user: dict[str, Any] = Depends(get_current_user),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """List learned household routines (proposed, approved, or rejected)."""
    try:
        routines = db.list_learned_routines(status=status_filter)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"routines": [serialize_record(r) for r in routines]}


@router.post("/api/iot/routines/discover")
def trigger_routine_discovery(
    _user: dict[str, Any] = Depends(require_roles("admin", "member")),
    pattern_engine: PatternDiscoveryEngine = Depends(get_pattern_engine),
) -> dict[str, Any]:
    """Manually trigger the data-driven Autonomous Pattern Discovery Engine."""
    discovered = pattern_engine.discover_patterns()
    return {"discovered": [serialize_record(r) for r in discovered]}


@router.post("/api/iot/routines/{routine_id}/respond")
def respond_to_routine(
    routine_id: int,
    payload: RoutineRespondRequest,
    _user: dict[str, Any] = Depends(require_roles("admin", "member")),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """Approve or reject a proposed learned routine."""
    target_status = "approved" if payload.decision in {"approve", "approved"} else "rejected"
    updated = db.update_learned_routine_status(routine_id=routine_id, status=target_status)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Routine {routine_id} not found")
    return {"routine": serialize_record(updated)}
