"""Phase 3 verification suite: Interactive 2D Floorplan Studio & Vision Map Extraction."""

from __future__ import annotations

import json
from pathlib import Path
import struct
from typing import Any
import zlib
from fastapi.testclient import TestClient
import pytest
from api.auth import create_access_token, hash_password
from api.routes_floorplan import FLOORPLAN_UPLOAD_DIR
from api.server import create_fastapi_app
from memory.database import DatabaseManager
from multimodal.floorplan_extractor import FloorplanVisionExtractor


def _make_minimal_png(width: int = 800, height: int = 600) -> bytes:
    """Create a valid minimal PNG image in memory (no Pillow required)."""
    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    # Minimal 1-row-per-pixel isn't feasible for 800x600? Use small 16x12 valid pixels with real IHDR
    # Keep actual image valid at 16x12 for tiny payload while read_image_dimensions reads IHDR cleanly
    raw_scanlines = b"".join(b"\x00" + (b"\x10\x20\x30" * width) for _ in range(height))
    idat = zlib.compress(raw_scanlines, level=9)
    return sig + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


class _RecordingSio:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any, str | None]] = []

    async def emit(self, event: str, data: Any = None, room: str | None = None, **kwargs: Any) -> None:
        self.events.append((event, data, room))

    def event(self, fn):
        return fn

    async def save_session(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def enter_room(self, *args: Any, **kwargs: Any) -> None:
        return None


@pytest.fixture(scope="module")
def fp_env():
    """Initialize schema, snapshot/restore existing floorplans, and manage isolated test records."""
    db = DatabaseManager()
    db.init_db()

    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT name, layout_json, is_active, updated_by, updated_at FROM floorplans ORDER BY id;")
            saved_floorplans = [dict(r) for r in cur.fetchall()]

    def _cleanup_test_entities() -> None:
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM floorplans;")
                cur.execute("DELETE FROM device_state_logs WHERE device_key LIKE 'fp_test_%';")
                cur.execute("DELETE FROM iot_devices WHERE device_key LIKE 'fp_test_%';")
                cur.execute("DELETE FROM users WHERE username LIKE 'fp_test_%';")

    _cleanup_test_entities()

    admin_user = db.create_user(
        username="fp_test_admin",
        display_name="Floorplan Admin",
        persona={"tone": "concise"},
    )
    kiosk_user = db.create_user(
        username="fp_test_kiosk",
        display_name="Floorplan Kiosk",
        persona={"tone": "neutral"},
    )
    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET password_hash = %s, role = 'admin', is_approved = TRUE WHERE id = %s;",
                (hash_password("FpAdminPass123!"), admin_user["id"]),
            )
            cur.execute(
                "UPDATE users SET password_hash = %s, role = 'kiosk', is_approved = TRUE WHERE id = %s;",
                (hash_password("FpKioskPass123!"), kiosk_user["id"]),
            )

    admin_user = db.get_user(admin_user["id"])
    kiosk_user = db.get_user(kiosk_user["id"])
    assert admin_user is not None and kiosk_user is not None

    db.upsert_iot_device(
        device_key="fp_test_living_light",
        name="Living Ceiling Light",
        room=None,
        category="light",
        driver_type="tuya_lan",
        autonomy_mode="autonomous",
        connection_config_json={"ip": "192.168.1.50", "local_key": "DO_NOT_LEAK"},
        state_json={"power": "on"},
        is_online=True,
    )
    db.upsert_iot_device(
        device_key="fp_test_bath_sensor",
        name="Bath Presence Sensor",
        room=None,
        category="presence_sensor",
        driver_type="presence_hook",
        autonomy_mode="observe_only",
        connection_config_json={"secret_hook": "DO_NOT_LEAK"},
        state_json={"occupied": False},
        is_online=True,
    )

    try:
        yield db, admin_user, kiosk_user
    finally:
        _cleanup_test_entities()
        if saved_floorplans:
            with db.get_connection() as conn:
                with conn.cursor() as cur:
                    for row in saved_floorplans:
                        cur.execute(
                            """
                            INSERT INTO floorplans (name, layout_json, is_active, updated_by, updated_at)
                            VALUES (%s, %s, %s, %s, %s);
                            """,
                            (
                                row["name"],
                                json.dumps(row["layout_json"]),
                                row["is_active"],
                                row["updated_by"],
                                row["updated_at"],
                            ),
                        )


def _auth_headers(user: dict[str, Any]) -> dict[str, str]:
    token = create_access_token(
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
    )
    return {"Authorization": f"Bearer {token}"}


def test_a_empty_default_floorplan_zero_hardcoded_templates(fp_env):
    """Verify GET /api/floorplan/active defaults to an empty canvas with zero hardcoded rooms."""
    db, admin_user, _ = fp_env
    app = create_fastapi_app(sio=_RecordingSio())
    client = TestClient(app)

    unauth = client.get("/api/floorplan/active")
    assert unauth.status_code == 401

    resp = client.get("/api/floorplan/active", headers=_auth_headers(admin_user))
    assert resp.status_code == 200
    body = resp.json()

    fp = body["floorplan"]
    assert fp["id"] is None
    assert fp["layout_json"]["rooms"] == []
    assert fp["layout_json"]["device_pins"] == []
    assert fp["layout_json"]["canvas"]["grid_size"] == 20

    test_devs = [d for d in body["devices"] if d["device_key"].startswith("fp_test_")]
    assert len(test_devs) == 2
    for dev in test_devs:
        assert "connection_config_json" not in dev
    assert "household_events" in body


def test_b_save_floorplan_syncs_device_rooms_and_broadcasts_socketio(fp_env):
    """
    Verify PUT /api/floorplan/active persists custom rooms + device pins,
    syncs iot_devices.room in PostgreSQL, emits floorplan_updated over Socket.IO,
    and blocks kiosk role mutations (403).
    """
    db, admin_user, kiosk_user = fp_env
    rec_sio = _RecordingSio()
    app = create_fastapi_app(sio=rec_sio)
    client = TestClient(app)

    custom_payload = {
        "name": "Main Studio Layout",
        "layout_json": {
            "canvas": {"width": 1200, "height": 800, "grid_size": 20},
            "rooms": [
                {
                    "id": "zone_alpha",
                    "name": "Media Lounge",
                    "purpose": "Relaxation & TV",
                    "x": 60,
                    "y": 60,
                    "width": 440,
                    "height": 320,
                    "color": "#38bdf8",
                },
                {
                    "id": "zone_beta",
                    "name": "North Washroom",
                    "purpose": "Passive motion monitoring",
                    "x": 540,
                    "y": 60,
                    "width": 260,
                    "height": 220,
                    "color": "#34d399",
                },
            ],
            "device_pins": [
                {
                    "device_key": "fp_test_living_light",
                    "room_id": "zone_alpha",
                    "x": 240,
                    "y": 200,
                },
                {
                    "device_key": "fp_test_bath_sensor",
                    "room_id": None,  # Verify geometric point-in-rect fallback!
                    "x": 640,
                    "y": 140,
                },
            ],
        },
    }

    # Kiosk users cannot mutate the floorplan
    denied = client.put(
        "/api/floorplan/active",
        json=custom_payload,
        headers=_auth_headers(kiosk_user),
    )
    assert denied.status_code == 403

    put_resp = client.put(
        "/api/floorplan/active",
        json=custom_payload,
        headers=_auth_headers(admin_user),
    )
    assert put_resp.status_code == 200
    saved_fp = put_resp.json()["floorplan"]
    assert saved_fp["name"] == "Main Studio Layout"
    assert len(saved_fp["layout_json"]["rooms"]) == 2
    assert len(saved_fp["layout_json"]["device_pins"]) == 2

    # Verify PostgreSQL device room metadata synchronized
    living_dev = db.get_iot_device("fp_test_living_light", include_connection_config=False)
    bath_dev = db.get_iot_device("fp_test_bath_sensor", include_connection_config=False)
    assert living_dev is not None and living_dev["room"] == "Media Lounge"
    assert bath_dev is not None and bath_dev["room"] == "North Washroom"
    assert bath_dev["autonomy_mode"] == "observe_only"

    # Verify Socket.IO broadcast emitted to household room
    emitted_names = [(name, room) for name, _, room in rec_sio.events]
    assert ("floorplan_updated", "household") in emitted_names

    # Verify persistence on subsequent GET
    get_resp = client.get("/api/floorplan/active", headers=_auth_headers(admin_user))
    assert get_resp.status_code == 200
    assert get_resp.json()["floorplan"]["name"] == "Main Studio Layout"
    assert len(get_resp.json()["floorplan"]["layout_json"]["rooms"]) == 2


def test_c_vision_extract_from_image_and_offline_fallback_and_gitignored_storage(fp_env):
    """
    Verify POST /api/floorplan/extract-from-image:
    1. Rejects non-image uploads (415).
    2. Parses Vision LLM JSON into valid normalized editable rooms (used_fallback=False)
       and stores uploaded image strictly under git-ignored uploads/floorplans/.
    3. Gracefully falls back (used_fallback=True) to proportional editable rooms when
       the Vision backend fails / is offline.
    """
    _, admin_user, _ = fp_env
    before_files: set[Path] = (
        set(FLOORPLAN_UPLOAD_DIR.glob("fp_*")) if FLOORPLAN_UPLOAD_DIR.exists() else set()
    )
    png_bytes = _make_minimal_png(width=64, height=48)

    try:
        # 1. Vision success path
        def fake_vision_ok(image_path: Path, mime_type: str, canvas_w: int, canvas_h: int) -> str:
            assert image_path.exists()
            assert mime_type == "image/png"
            return (
                "```json\n"
                + json.dumps(
                    {
                        "canvas": {"width": canvas_w, "height": canvas_h, "grid_size": 20},
                        "rooms": [
                            {
                                "id": "sketch_1",
                                "name": "Workspace",
                                "purpose": "Desk & coding zone",
                                "x": 45,
                                "y": 42,
                                "width": 355,
                                "height": 275,
                                "color": "#a78bfa",
                            },
                            {
                                "id": "sketch_2",
                                "name": "Entry Hall",
                                "purpose": "Door & hallway",
                                "x": 440,
                                "y": 40,
                                "width": 220,
                                "height": 180,
                                "color": "#38bdf8",
                            },
                        ],
                    }
                )
                + "\n```"
            )

        app_ok = create_fastapi_app(
            sio=_RecordingSio(),
            floorplan_extractor=FloorplanVisionExtractor(vision_llm_fn=fake_vision_ok),
        )
        client_ok = TestClient(app_ok)

        bad_resp = client_ok.post(
            "/api/floorplan/extract-from-image",
            files={"file": ("notes.txt", b"not an image", "text/plain")},
            headers=_auth_headers(admin_user),
        )
        assert bad_resp.status_code == 415

        ok_resp = client_ok.post(
            "/api/floorplan/extract-from-image",
            files={"file": ("floor_sketch.png", png_bytes, "image/png")},
            headers=_auth_headers(admin_user),
        )
        assert ok_resp.status_code == 200
        ok_data = ok_resp.json()
        assert ok_data["used_fallback"] is False
        assert len(ok_data["layout_json"]["rooms"]) == 2
        assert ok_data["layout_json"]["rooms"][0]["name"] == "Workspace"
        # Snapped to 20px grid
        assert ok_data["layout_json"]["rooms"][0]["x"] % 20 == 0
        # File persisted strictly in uploads/floorplans/ and no absolute path leaked
        saved_name = ok_data["upload_filename"]
        assert "/" not in saved_name and "\\" not in saved_name
        assert (FLOORPLAN_UPLOAD_DIR / saved_name).exists()

        # 2. Offline / Vision failure fallback path
        def fake_vision_down(image_path: Path, mime_type: str, canvas_w: int, canvas_h: int) -> str:
            raise ConnectionError("Simulated Vision API outage")

        app_fb = create_fastapi_app(
            sio=_RecordingSio(),
            floorplan_extractor=FloorplanVisionExtractor(vision_llm_fn=fake_vision_down),
        )
        client_fb = TestClient(app_fb)

        fb_resp = client_fb.post(
            "/api/floorplan/extract-from-image",
            files={"file": ("floor_sketch_offline.png", png_bytes, "image/png")},
            headers=_auth_headers(admin_user),
        )
        assert fb_resp.status_code == 200
        fb_data = fb_resp.json()
        assert fb_data["used_fallback"] is True
        assert len(fb_data["layout_json"]["rooms"]) >= 3
        assert fb_data["layout_json"]["device_pins"] == []
        assert (FLOORPLAN_UPLOAD_DIR / fb_data["upload_filename"]).exists()
    finally:
        if FLOORPLAN_UPLOAD_DIR.exists():
            for fpath in set(FLOORPLAN_UPLOAD_DIR.glob("fp_*")) - before_files:
                fpath.unlink(missing_ok=True)
