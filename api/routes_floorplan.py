"""Authenticated REST endpoints for 2D Floorplan Studio & Vision Photo-to-2D Extraction."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
import uuid
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from api.auth import get_current_user, get_db, require_roles
from api.routes_core import serialize_record
from config.settings import settings
from core.logger import jarvis_logger
from iot.manager import _serialize_device
from memory.database import DatabaseManager
from multimodal.floorplan_extractor import FloorplanVisionExtractor

router = APIRouter(tags=["floorplan"])

FLOORPLAN_UPLOAD_DIR = settings.BASE_DIR / "uploads" / "floorplans"
MAX_FLOORPLAN_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

ALLOWED_IMAGE_MIMES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
}
ALLOWED_IMAGE_EXTS: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


class CanvasDimensions(BaseModel):
    width: int = Field(default=1200, ge=400, le=4000)
    height: int = Field(default=800, ge=300, le=3000)
    grid_size: int = Field(default=20, ge=5, le=100)


class FloorplanRoomModel(BaseModel):
    id: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=100)
    purpose: str = Field(default="", max_length=200)
    x: float = Field(..., ge=0, le=4000)
    y: float = Field(..., ge=0, le=3000)
    width: float = Field(..., ge=40, le=4000)
    height: float = Field(..., ge=40, le=3000)
    color: str = Field(default="#38bdf8", max_length=32)


class FloorplanDevicePinModel(BaseModel):
    device_key: str = Field(..., min_length=1, max_length=120)
    room_id: str | None = Field(default=None, max_length=80)
    x: float = Field(..., ge=0, le=4000)
    y: float = Field(..., ge=0, le=3000)


class FloorplanLayoutModel(BaseModel):
    canvas: CanvasDimensions = Field(default_factory=CanvasDimensions)
    rooms: list[FloorplanRoomModel] = Field(default_factory=list)
    device_pins: list[FloorplanDevicePinModel] = Field(default_factory=list)


class FloorplanUpdateRequest(BaseModel):
    name: str = Field(default="Home Floorplan", min_length=1, max_length=150)
    layout_json: FloorplanLayoutModel


def _resolve_room_name_for_pin(
    pin: FloorplanDevicePinModel,
    rooms: list[FloorplanRoomModel],
    room_by_id: dict[str, FloorplanRoomModel],
) -> str | None:
    if pin.room_id and pin.room_id in room_by_id:
        return room_by_id[pin.room_id].name
    for room in rooms:
        if room.x <= pin.x <= (room.x + room.width) and room.y <= pin.y <= (room.y + room.height):
            return room.name
    return None


def _ensure_upload_dir() -> Path:
    FLOORPLAN_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return FLOORPLAN_UPLOAD_DIR.resolve()


def get_floorplan_extractor(request: Request) -> FloorplanVisionExtractor:
    return request.app.state.floorplan_extractor


@router.get("/api/floorplan/active")
def get_active_floorplan_state(
    _current_user: dict[str, Any] = Depends(get_current_user),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Return the active 2D floorplan layout hydrated with public IoT devices
    (omitting connection_config_json) and recent household events.
    Defaults to an empty editable canvas when no layout has been saved yet.
    """
    floorplan = serialize_record(db.get_active_floorplan())
    devices = [_serialize_device(d) for d in db.list_iot_devices(include_connection_config=False)]
    household_events = [serialize_record(ev) for ev in db.list_household_events(limit=25)]
    return {
        "floorplan": floorplan,
        "devices": devices,
        "household_events": household_events,
    }


@router.put("/api/floorplan/active")
async def save_active_floorplan_state(
    payload: FloorplanUpdateRequest,
    request: Request,
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Persist the edited 2D rooms and device pins layout, synchronize room names
    onto mapped IoT devices, and broadcast `floorplan_updated` over Socket.IO.
    """
    uid = int(current_user["id"])
    saved = db.save_active_floorplan(
        layout_json=payload.layout_json.model_dump(),
        name=payload.name,
        updated_by=uid,
    )

    rooms = payload.layout_json.rooms
    room_by_id = {room.id: room for room in rooms}
    for pin in payload.layout_json.device_pins:
        matched_room_name = _resolve_room_name_for_pin(pin, rooms, room_by_id)
        try:
            db.update_iot_device_metadata(
                device_key=pin.device_key,
                room=matched_room_name,
                clear_room=(matched_room_name is None),
            )
        except ValueError:
            jarvis_logger.bind(device_key=pin.device_key).debug(
                "Skipped room metadata sync for unvalidated device pin"
            )

    serialized_fp = serialize_record(saved)
    devices = [_serialize_device(d) for d in db.list_iot_devices(include_connection_config=False)]

    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit("floorplan_updated", {"floorplan": serialized_fp}, room="household")

    return {
        "floorplan": serialized_fp,
        "devices": devices,
    }


@router.post("/api/floorplan/extract-from-image")
async def extract_floorplan_from_image(
    file: UploadFile = File(...),
    current_user: dict[str, Any] = Depends(require_roles("admin", "member")),
    extractor: FloorplanVisionExtractor = Depends(get_floorplan_extractor),
) -> dict[str, Any]:
    """
    Accept an uploaded PNG/JPEG/WEBP floorplan photo or sketch, store it strictly
    inside the git-ignored `uploads/floorplans/` directory, and return an editable
    2D room layout extracted via the Vision pipeline (with offline fallback).
    """
    raw_filename = file.filename or ""
    suffix = Path(raw_filename).suffix.lower()
    content_type = (file.content_type or "").strip().lower()

    if content_type in ALLOWED_IMAGE_MIMES:
        ext = ALLOWED_IMAGE_MIMES[content_type]
        resolved_mime = "image/jpeg" if content_type == "image/jpg" else content_type
    elif suffix in ALLOWED_IMAGE_EXTS:
        ext = ".jpg" if suffix == ".jpeg" else suffix
        resolved_mime = ALLOWED_IMAGE_EXTS[suffix]
    else:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported file type. Upload a PNG, JPG, or WEBP floorplan image.",
        )

    data = await file.read(MAX_FLOORPLAN_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded floorplan image is empty.",
        )
    if len(data) > MAX_FLOORPLAN_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Floorplan image exceeds the 10 MB size limit.",
        )

    upload_dir = _ensure_upload_dir()
    safe_name = f"fp_{uuid.uuid4().hex}{ext}"
    target_path = (upload_dir / safe_name).resolve()
    if target_path.parent != upload_dir:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid upload path.",
        )

    target_path.write_bytes(data)

    uid = int(current_user["id"])
    layout_json, used_fallback = await asyncio.to_thread(
        extractor.extract_layout_from_image,
        target_path,
        resolved_mime,
        uid,
    )

    return {
        "layout_json": layout_json,
        "used_fallback": used_fallback,
        "upload_filename": safe_name,
    }
