"""Phase 4 verification suite: Unified PWA APIs, Family Board, Agent Relay, Voice Chat, & Ambient Kiosk."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from fastapi.testclient import TestClient
import pytest
from api.auth import create_access_token, hash_password
from api.routes_core import MAX_VOICE_UPLOAD_BYTES
from api.server import create_fastapi_app
from brain.router import BrainRouter
from config.settings import settings
from core.orchestrator import JarvisOrchestrator
from memory.database import DatabaseManager
from memory.memory_manager import MemoryManager
from multimodal.processor import MultimodalProcessor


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


def _auth_headers(user: dict[str, Any]) -> dict[str, str]:
    token = create_access_token(
        user_id=int(user["id"]),
        username=str(user["username"]),
        role=str(user["role"]),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def pwa4_env():
    """Initialize schema and create isolated pwa4_* users, cleaning up all test rows afterwards."""
    db = DatabaseManager()
    db.init_db()

    def _cleanup() -> None:
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users WHERE username LIKE 'pwa4_%';")
                uids = [int(r["id"]) for r in cur.fetchall()]
                if uids:
                    cur.execute("DELETE FROM agent_handshakes WHERE from_user_id = ANY(%s) OR to_user_id = ANY(%s);", (uids, uids))
                    cur.execute("DELETE FROM family_board_items WHERE created_by_user_id = ANY(%s);", (uids,))
                    cur.execute("DELETE FROM tasks WHERE user_id = ANY(%s);", (uids,))
                    cur.execute("DELETE FROM proactive_messages WHERE user_id = ANY(%s);", (uids,))
                    cur.execute("DELETE FROM thought_traces WHERE user_id = ANY(%s);", (uids,))
                    cur.execute("DELETE FROM user_preferences WHERE user_id = ANY(%s);", (uids,))
                cur.execute("DELETE FROM household_events WHERE package_name LIKE 'com.pwa4test.%';")
                cur.execute("DELETE FROM iot_devices WHERE device_key LIKE 'pwa4_%';")
                cur.execute("DELETE FROM users WHERE username LIKE 'pwa4_%';")

    _cleanup()

    specs = [
        ("pwa4_admin", "PWA4 Admin", "admin", {"tone": "direct", "rules": ["SECRET_ADMIN_RULE"]}),
        ("pwa4_member_a", "PWA4 Member A", "member", {"tone": "casual", "rules": ["SECRET_MEMBER_A_RULE"]}),
        ("pwa4_member_b", "PWA4 Member B", "member", {"tone": "calm", "rules": ["SECRET_MEMBER_B_RULE"]}),
        ("pwa4_kiosk", "PWA4 Kiosk", "kiosk", {"tone": "neutral"}),
    ]
    users: dict[str, dict[str, Any]] = {}
    for uname, dname, role, persona in specs:
        created = db.create_user(username=uname, display_name=dname, persona=persona)
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET password_hash = %s, role = %s, is_approved = TRUE WHERE id = %s;",
                    (hash_password("Pwa4TestPass!"), role, created["id"]),
                )
        refreshed = db.get_user(int(created["id"]))
        assert refreshed is not None
        users[uname] = refreshed

    try:
        yield db, users
    finally:
        _cleanup()


def test_a_family_board_crud_socketio_and_kiosk_restrictions(pwa4_env):
    """
    Verify:
    - FamilyBoard POST/GET/DELETE works and emits `family_board_updated` to 'household'.
    - `kiosk` role gets 403 on POST/DELETE /api/family/board, /api/tasks, and /api/chat.
    - Private task CRUD works for member_a and isolates strictly from member_b (404 cross-update).
    """
    _, users = pwa4_env
    member_a = users["pwa4_member_a"]
    member_b = users["pwa4_member_b"]
    kiosk = users["pwa4_kiosk"]

    rec_sio = _RecordingSio()
    app = create_fastapi_app(sio=rec_sio)
    client = TestClient(app)

    # Create shared board item
    create_res = client.post(
        "/api/family/board",
        json={"item_type": "announcement", "title": "PWA4_BOARD_GUESTS_TONIGHT"},
        headers=_auth_headers(member_a),
    )
    assert create_res.status_code == 201
    board_item_id = create_res.json()["item"]["id"]
    assert any(
        ev == "family_board_updated" and room == "household" and data.get("action") == "created"
        for ev, data, room in rec_sio.events
    )

    # Readable by member_b and kiosk
    list_res = client.get("/api/family/board", headers=_auth_headers(kiosk))
    assert list_res.status_code == 200
    assert any(item["id"] == board_item_id for item in list_res.json()["items"])

    # Kiosk blocked from mutations & private endpoints
    assert client.post(
        "/api/family/board",
        json={"item_type": "announcement", "title": "SHOULD_FAIL"},
        headers=_auth_headers(kiosk),
    ).status_code == 403
    assert client.delete(
        f"/api/family/board/{board_item_id}",
        headers=_auth_headers(kiosk),
    ).status_code == 403
    assert client.get("/api/tasks", headers=_auth_headers(kiosk)).status_code == 403
    assert client.post(
        "/api/tasks",
        json={"title": "KIOSK_BLOCKED_TASK"},
        headers=_auth_headers(kiosk),
    ).status_code == 403
    assert client.post(
        "/api/chat",
        json={"message": "hello"},
        headers=_auth_headers(kiosk),
    ).status_code == 403

    # Delete board item -> broadcasts family_board_updated
    del_res = client.delete(
        f"/api/family/board/{board_item_id}",
        headers=_auth_headers(member_b),
    )
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True
    assert any(
        ev == "family_board_updated" and room == "household" and data.get("action") == "deleted"
        for ev, data, room in rec_sio.events
    )

    # Private task CRUD & isolation
    task_res = client.post(
        "/api/tasks",
        json={"title": "PWA4_PRIVATE_TASK_A", "priority": 2},
        headers=_auth_headers(member_a),
    )
    assert task_res.status_code == 201
    task_id = task_res.json()["task"]["id"]

    # Member B sees zero of Member A's tasks and cannot mutate it
    mb_tasks = client.get("/api/tasks", headers=_auth_headers(member_b))
    assert mb_tasks.status_code == 200
    assert all(t["id"] != task_id for t in mb_tasks.json()["tasks"])
    cross_patch = client.patch(
        f"/api/tasks/{task_id}/status",
        json={"status": "completed"},
        headers=_auth_headers(member_b),
    )
    assert cross_patch.status_code == 404

    # Member A completes own task cleanly
    ok_patch = client.patch(
        f"/api/tasks/{task_id}/status",
        json={"status": "completed"},
        headers=_auth_headers(member_a),
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["task"]["status"] == "completed"


def test_b_family_members_privacy_and_agent_relay_dnd_handshake(pwa4_env):
    """
    Verify:
    - GET /api/family/members exposes ONLY id, username, display_name, role (no secrets/persona).
    - Kiosk role gets 403 on GET /api/family/members.
    - POST /api/family/relay respects recipient DND ('queued') and emits `agent_relay_update`
      strictly to user:{from_id} and user:{to_id}.
    - Only the target recipient can respond (third-party admin gets 403).
    """
    db, users = pwa4_env
    admin = users["pwa4_admin"]
    member_a = users["pwa4_member_a"]
    member_b = users["pwa4_member_b"]
    kiosk = users["pwa4_kiosk"]

    rec_sio = _RecordingSio()
    mm = MemoryManager(db_manager=db)
    orch = JarvisOrchestrator(memory_manager=mm)
    app = create_fastapi_app(orchestrator=orch, sio=rec_sio)
    client = TestClient(app)

    assert client.get("/api/family/members", headers=_auth_headers(kiosk)).status_code == 403

    mem_res = client.get("/api/family/members", headers=_auth_headers(member_a))
    assert mem_res.status_code == 200
    members = mem_res.json()["members"]
    assert len(members) >= 3
    for m in members:
        assert set(m.keys()) == {"id", "username", "display_name", "role"}
        assert "password_hash" not in m
        assert "persona" not in m
        assert "telegram_id" not in m

    # Enable DND on Member B
    orch.governor.set_dnd(user_id=int(member_b["id"]), enabled=True)
    rec_sio.events.clear()

    relay_res = client.post(
        "/api/family/relay",
        json={
            "to_user_id": int(member_b["id"]),
            "intent": "spare_key_check",
            "message": "Do you have the spare key?",
        },
        headers=_auth_headers(member_a),
    )
    assert relay_res.status_code == 201
    rdata = relay_res.json()
    assert rdata["delivery_status"] == "queued"
    handshake_id = rdata["handshake"]["id"]

    relay_rooms = {room for ev, _, room in rec_sio.events if ev == "agent_relay_update"}
    assert relay_rooms == {f"user:{member_a['id']}", f"user:{member_b['id']}"}
    assert "household" not in relay_rooms

    # Third party cannot respond to Member B's handshake
    forbidden_reply = client.post(
        f"/api/family/relay/{handshake_id}/respond",
        json={"reply_text": "unauthorized spoof"},
        headers=_auth_headers(admin),
    )
    assert forbidden_reply.status_code == 403

    # Authorized recipient responds cleanly
    ok_reply = client.post(
        f"/api/family/relay/{handshake_id}/respond",
        json={"reply_text": "Yes, on the hallway shelf."},
        headers=_auth_headers(member_b),
    )
    assert ok_reply.status_code == 200
    assert ok_reply.json()["handshake"]["status"] == "answered"
    assert ok_reply.json()["handshake"]["response_text"] == "Yes, on the hallway shelf."

    # Disable DND afterwards to keep fixture state clean
    orch.governor.set_dnd(user_id=int(member_b["id"]), enabled=False)


def test_c_voice_chat_validation_temp_cleanup_and_offline_fallback(pwa4_env, monkeypatch: pytest.MonkeyPatch):
    """
    Verify POST /api/chat/voice:
    - Rejects unsupported MIME type (415) and oversized audio (> 10 MB -> 413).
    - Processes valid audio temporarily (no audio left inside repository tree),
      returning {transcript, response, pending_approval}.
    - Degrades gracefully when STT hooks fail without returning HTTP 500.
    """
    db, users = pwa4_env
    member_a = users["pwa4_member_a"]
    monkeypatch.setattr(settings, "OFFLINE_MODE", False)

    def fake_online_llm(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        return f"Voice reply received: {prompt[:60]}"

    def fake_stt(audio_path: Path) -> str:
        assert audio_path.exists()
        # Must live outside repo tree (OS temp dir)
        assert not audio_path.resolve().is_relative_to(settings.BASE_DIR.resolve())
        return "Hello Jarvis check my board"

    mm = MemoryManager(db_manager=db)
    brain = BrainRouter(memory_manager=mm, llm_caller=fake_online_llm)
    multimodal = MultimodalProcessor(cloud_stt_fn=fake_stt)
    orch = JarvisOrchestrator(memory_manager=mm, brain_router=brain, multimodal=multimodal)
    client = TestClient(create_fastapi_app(orchestrator=orch))

    # 1. Invalid MIME -> 415
    bad_mime = client.post(
        "/api/chat/voice",
        files={"file": ("note.txt", b"not audio", "text/plain")},
        headers=_auth_headers(member_a),
    )
    assert bad_mime.status_code == 415

    # 2. Oversized (> 10 MB) -> 413
    oversized = client.post(
        "/api/chat/voice",
        files={"file": ("huge.webm", b"\x00" * (MAX_VOICE_UPLOAD_BYTES + 1), "audio/webm")},
        headers=_auth_headers(member_a),
    )
    assert oversized.status_code == 413

    # 3. Valid audio turn
    before_webm = set(settings.BASE_DIR.rglob("jarvis_voice_*"))
    ok_res = client.post(
        "/api/chat/voice",
        files={"file": ("turn.webm", b"WEBM_FAKE_BYTES", "audio/webm;codecs=opus")},
        headers=_auth_headers(member_a),
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["transcript"] == "Hello Jarvis check my board"
    assert "response" in body and body["response"]
    assert body["used_fallback"] is False
    assert "pending_approval" in body
    assert set(settings.BASE_DIR.rglob("jarvis_voice_*")) == before_webm

    # 4. STT outage fallback -> graceful 200 response
    def broken_stt(audio_path: Path) -> str:
        raise RuntimeError("Simulated STT engine crash")

    mm_fb = MultimodalProcessor(cloud_stt_fn=broken_stt, local_stt_fn=broken_stt)
    orch_fb = JarvisOrchestrator(memory_manager=mm, brain_router=brain, multimodal=mm_fb)
    client_fb = TestClient(create_fastapi_app(orchestrator=orch_fb))

    fb_res = client_fb.post(
        "/api/chat/voice",
        files={"file": ("turn_offline.webm", b"WEBM_FAKE_BYTES", "audio/webm")},
        headers=_auth_headers(member_a),
    )
    assert fb_res.status_code == 200
    fb_body = fb_res.json()
    assert fb_body["used_fallback"] is True
    assert "fallback" in fb_body["transcript"].lower()
    assert fb_body["response"]


def test_d_system_ambient_kiosk_access_and_zero_private_leakage(pwa4_env):
    """
    Verify GET /api/system/ambient:
    - Accessible by `kiosk` role (200 OK).
    - Returns server_time, devices_summary, pinned_board_items, latest_lock_event.
    - Contains ZERO private tasks, personal chats, or device connection_config_json secrets.
    """
    db, users = pwa4_env
    member_a = users["pwa4_member_a"]
    kiosk = users["pwa4_kiosk"]

    secret_task_marker = "TOP_SECRET_PERSONAL_TASK_PWA4_XYZ"
    secret_device_key_marker = "TUYA_LOCAL_SECRET_KEY_SHOULD_NOT_LEAK_PWA4"

    db.create_task(user_id=int(member_a["id"]), title=secret_task_marker, priority=1)
    db.upsert_iot_device(
        device_key="pwa4_hall_light",
        name="PWA4 Hall Light",
        room="Hall",
        category="light",
        driver_type="tuya_lan",
        autonomy_mode="autonomous",
        connection_config_json={"local_key": secret_device_key_marker},
        state_json={"power": "on"},
        is_online=True,
    )
    db.create_family_board_item(
        created_by_user_id=int(member_a["id"]),
        item_type="announcement",
        title="PWA4_PINNED_AMBIENT_NOTE",
    )
    db.create_household_event(
        source_app="QuixLock",
        package_name="com.pwa4test.lock",
        title="Front Door Lock",
        body="Locked via keypad",
        event_type="smart_lock",
    )

    client = TestClient(create_fastapi_app())
    amb_res = client.get("/api/system/ambient", headers=_auth_headers(kiosk))
    assert amb_res.status_code == 200
    data = amb_res.json()

    assert data["server_time"]
    assert data["devices_summary"]["total"] >= 1
    assert data["devices_summary"]["online"] >= 1
    assert data["devices_summary"]["active"] >= 1
    assert any(item["title"] == "PWA4_PINNED_AMBIENT_NOTE" for item in data["pinned_board_items"])
    assert data["latest_lock_event"] is not None
    assert data["latest_lock_event"]["title"] == "Front Door Lock"

    serialized = json.dumps(data)
    assert secret_task_marker not in serialized
    assert secret_device_key_marker not in serialized
    assert "connection_config_json" not in serialized
