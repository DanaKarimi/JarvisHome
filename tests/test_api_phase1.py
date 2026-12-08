"""Phase 1 verification suite for FastAPI + Socket.IO Core, Auth/Approval, Isolation, and Tablet Bridge."""

from __future__ import annotations

from typing import Any
from fastapi.testclient import TestClient
import pytest
import socketio
from api.routes_ingest import SlidingWindowRateLimiter
from api.server import create_asgi_app, create_fastapi_app
from brain.router import BrainRouter
from config.settings import settings
from core.orchestrator import JarvisOrchestrator
from memory.database import DatabaseManager
from memory.memory_manager import MemoryManager


@pytest.fixture(scope="module")
def phase1_api_env():
    """
    Initialize schema, isolate pre-existing admin accounts during the bootstrap test,
    and clean up test records cleanly afterwards.
    """
    db = DatabaseManager()
    db.init_db()
    saved_admin_ids: list[int] = []

    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM household_events WHERE package_name LIKE 'com.test.%';")
            cur.execute("DELETE FROM users WHERE username LIKE 'api_test_%';")
            cur.execute("SELECT id FROM users WHERE role = 'admin';")
            saved_admin_ids = [int(r["id"]) for r in cur.fetchall()]
            if saved_admin_ids:
                cur.execute(
                    "UPDATE users SET role = 'member' WHERE id = ANY(%s);",
                    (saved_admin_ids,),
                )

    try:
        yield db
    finally:
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM household_events WHERE package_name LIKE 'com.test.%';")
                cur.execute("DELETE FROM users WHERE username LIKE 'api_test_%';")
                if saved_admin_ids:
                    cur.execute(
                        "UPDATE users SET role = 'admin' WHERE id = ANY(%s);",
                        (saved_admin_ids,),
                    )


def test_a_first_user_admin_bootstrap_and_unlimited_registration_approval_flow(
    phase1_api_env: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Verify:
    - First registered user when 0 approved admins exist becomes role='admin', is_approved=True.
    - Unlimited subsequent self-registrations become role='member', is_approved=False.
    - Unapproved users receive 403 Forbidden on login until approved by an admin.
    - Admin can list users, approve accounts, and update roles (admin/member/kiosk).
    """
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_phase1_jwt_secret_key_for_signing_32bytes")
    fastapi_app = create_fastapi_app()

    with TestClient(fastapi_app) as client:
        # 1. First user -> auto-bootstrapped as approved admin
        reg_admin = client.post(
            "/api/auth/register",
            json={
                "username": "api_test_admin",
                "password": "AdminPass123!",
                "display_name": "Household Admin",
            },
        )
        assert reg_admin.status_code == 201
        admin_user = reg_admin.json()["user"]
        assert admin_user["role"] == "admin"
        assert admin_user["is_approved"] is True

        # Admin logs in immediately (200 + JWT)
        login_admin = client.post(
            "/api/auth/login",
            json={"username": "api_test_admin", "password": "AdminPass123!"},
        )
        assert login_admin.status_code == 200
        admin_token = login_admin.json()["access_token"]
        assert admin_token

        # 2. Register 3 additional users (verifying no user count cap, all pending approval)
        created_members: list[dict[str, Any]] = []
        for idx in range(1, 4):
            uname = f"api_test_member_{idx}"
            res = client.post(
                "/api/auth/register",
                json={
                    "username": uname,
                    "password": f"MemberPass{idx}!",
                    "display_name": f"Family Member {idx}",
                },
            )
            assert res.status_code == 201
            u = res.json()["user"]
            assert u["role"] == "member"
            assert u["is_approved"] is False
            created_members.append(u)

        # Duplicate username rejected cleanly with 409
        dup = client.post(
            "/api/auth/register",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        assert dup.status_code == 409

        # 3. Unapproved user login returns 403 Forbidden (wrong password returns 401)
        bad_pw = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "WrongPassword"},
        )
        assert bad_pw.status_code == 401

        unapproved_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        assert unapproved_login.status_code == 403

        # 4. Admin lists users, approves members 1, 2, 3, and changes member 3 to 'kiosk'
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        listed = client.get("/api/admin/users", headers=admin_headers)
        assert listed.status_code == 200
        usernames = {u["username"] for u in listed.json()["users"]}
        assert {"api_test_admin", "api_test_member_1", "api_test_member_2", "api_test_member_3"} <= usernames

        for m in created_members:
            app_res = client.post(f"/api/admin/users/{m['id']}/approve", headers=admin_headers)
            assert app_res.status_code == 200
            assert app_res.json()["user"]["is_approved"] is True

        kiosk_res = client.patch(
            f"/api/admin/users/{created_members[2]['id']}/role",
            json={"role": "kiosk"},
            headers=admin_headers,
        )
        assert kiosk_res.status_code == 200
        assert kiosk_res.json()["user"]["role"] == "kiosk"

        # 5. Newly approved member logs in successfully (200)
        m1_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        assert m1_login.status_code == 200
        assert m1_login.json()["user"]["role"] == "member"
        assert m1_login.json()["access_token"]


def test_b_strict_user_isolation_and_admin_guardrails(
    phase1_api_env: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Verify strict user_id isolation between two approved family members and role guards:
    - Member 1's tasks and pending Red-Light approvals are invisible to Member 2.
    - Member 2 attempting to view Member 1's scoped tasks or resolve Member 1's approval gets 403.
    - Non-admin members attempting to call `/api/admin/*` receive 403.
    """
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_phase1_jwt_secret_key_for_signing_32bytes")
    fastapi_app = create_fastapi_app()

    with TestClient(fastapi_app) as client:
        m1_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        m2_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_2", "password": "MemberPass2!"},
        )
        m1_id = m1_login.json()["user"]["id"]
        m1_headers = {"Authorization": f"Bearer {m1_login.json()['access_token']}"}
        m2_headers = {"Authorization": f"Bearer {m2_login.json()['access_token']}"}

        # Member 1 creates a private task and triggers a RED-light approval via /api/chat
        add_task_res = client.post(
            "/api/chat",
            json={"message": "add task: MEMBER1_SECRET_PROJECT_REVIEW"},
            headers=m1_headers,
        )
        assert add_task_res.status_code == 200
        assert "MEMBER1_SECRET_PROJECT_REVIEW" in add_task_res.json()["reply"]

        red_res = client.post(
            "/api/chat",
            json={"message": "run: sudo rm -rf /tmp/sensitive_m1"},
            headers=m1_headers,
        )
        assert red_res.status_code == 200
        assert red_res.json()["requires_approval"] is True
        approval_id = red_res.json()["approval_request"]["id"]

        # Member 2 checks their own dashboard overview -> sees ZERO of Member 1's tasks or approvals
        m2_overview = client.get("/api/dashboard/overview", headers=m2_headers)
        assert m2_overview.status_code == 200
        m2_data = m2_overview.json()
        assert all("MEMBER1_SECRET_PROJECT_REVIEW" not in t["title"] for t in m2_data["tasks"])
        assert all(a["id"] != approval_id for a in m2_data["pending_approvals"])

        # Member 2 attempting to read Member 1's tasks -> 403 Forbidden
        cross_tasks = client.get(f"/api/users/{m1_id}/tasks", headers=m2_headers)
        assert cross_tasks.status_code == 403

        # Member 2 attempting to resolve Member 1's pending approval -> 403 Forbidden
        cross_resolve = client.post(
            f"/api/approvals/{approval_id}/resolve",
            json={"approved": True},
            headers=m2_headers,
        )
        assert cross_resolve.status_code == 403

        # Non-admin members attempting admin endpoints -> 403 Forbidden
        assert client.get("/api/admin/users", headers=m1_headers).status_code == 403
        assert client.post(f"/api/admin/users/{m1_id}/approve", headers=m2_headers).status_code == 403
        assert client.patch(
            f"/api/admin/users/{m1_id}/role",
            json={"role": "admin"},
            headers=m2_headers,
        ).status_code == 403


def test_c_tablet_notification_ingest_auth_persistence_and_socketio_broadcast(
    phase1_api_env: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Verify Tablet Background Notification Bridge:
    - Missing or invalid `X-Device-Token` returns 401 Unauthorized.
    - Valid `X-Device-Token` classifies & stores notification in PostgreSQL `household_events`,
      broadcasts `household_event` over Socket.IO, and surfaces in `/api/dashboard/overview`.
    - Exceeding per-token rate limit returns 429 Too Many Requests.
    - ASGIApp wrapper builds cleanly.
    """
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_phase1_jwt_secret_key_for_signing_32bytes")
    monkeypatch.setattr(settings, "TABLET_BRIDGE_TOKEN", "tablet_test_bridge_token_value")

    sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
    emitted_events: list[tuple[str, Any]] = []
    orig_emit = sio.emit

    async def spy_emit(event: str, data: Any = None, **kwargs: Any):
        emitted_events.append((event, data))
        return await orig_emit(event, data, **kwargs)

    monkeypatch.setattr(sio, "emit", spy_emit)

    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    fastapi_app = create_fastapi_app(sio=sio, rate_limiter=limiter)
    asgi_app = create_asgi_app(sio=sio, rate_limiter=limiter)
    assert isinstance(asgi_app, socketio.ASGIApp)

    with TestClient(fastapi_app) as client:
        sample_payload = {
            "package_name": "com.test.quixlock",
            "app_name": "QuixHome",
            "title": "Front Door Lock",
            "body": "Front Door unlocked by User 1 via fingerprint",
            "timestamp": "2026-12-08T03:00:00Z",
            "extras": {"battery_pct": 88},
        }

        # 1. Missing X-Device-Token -> 401
        missing_tok = client.post("/api/ingest/notification", json=sample_payload)
        assert missing_tok.status_code == 401

        # 2. Invalid X-Device-Token -> 401
        bad_tok = client.post(
            "/api/ingest/notification",
            json=sample_payload,
            headers={"X-Device-Token": "wrong_token"},
        )
        assert bad_tok.status_code == 401

        # 3. Valid X-Device-Token -> 201 Created, persisted as smart_lock, Socket.IO broadcast emitted
        valid_headers = {"X-Device-Token": "tablet_test_bridge_token_value"}
        ok_res = client.post("/api/ingest/notification", json=sample_payload, headers=valid_headers)
        assert ok_res.status_code == 201
        ev = ok_res.json()["event"]
        assert ev["source_app"] == "QuixHome"
        assert ev["package_name"] == "com.test.quixlock"
        assert ev["event_type"] == "smart_lock"
        assert "Front Door unlocked" in ev["body"]

        assert any(name == "household_event" and payload["id"] == ev["id"] for name, payload in emitted_events)

        # Verify event appears in authenticated dashboard overview
        m1_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        m1_headers = {"Authorization": f"Bearer {m1_login.json()['access_token']}"}
        ov = client.get("/api/dashboard/overview", headers=m1_headers)
        assert ov.status_code == 200
        assert any(item["id"] == ev["id"] for item in ov.json()["household_events"])

        # 4. Rate limiter test: 2nd request succeeds, 3rd request within window returns 429
        second_res = client.post("/api/ingest/notification", json=sample_payload, headers=valid_headers)
        assert second_res.status_code == 201
        third_res = client.post("/api/ingest/notification", json=sample_payload, headers=valid_headers)
        assert third_res.status_code == 429


def test_d_web_chat_routes_through_orchestrator_to_online_llm(
    phase1_api_env: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Verify `POST /api/chat` routes through `JarvisOrchestrator` with `channel='web'`,
    causing `BrainRouter` to invoke the Online LLM path (zero local Ollama calls).
    """
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_phase1_jwt_secret_key_for_signing_32bytes")
    monkeypatch.setattr(settings, "OFFLINE_MODE", False)

    online_calls: list[tuple[str, str, str]] = []
    local_calls: list[tuple[str, str, str]] = []

    def spy_online(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        online_calls.append((tier, model, prompt))
        return "پاسخ آنلاین از جرویس وب"

    def spy_local(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        local_calls.append((tier, model, prompt))
        return "local"

    mm = MemoryManager(db_manager=phase1_api_env)
    brain = BrainRouter(memory_manager=mm, llm_caller=spy_online, local_llm_caller=spy_local)
    orch = JarvisOrchestrator(memory_manager=mm, brain_router=brain)
    fastapi_app = create_fastapi_app(orchestrator=orch)

    with TestClient(fastapi_app) as client:
        m1_login = client.post(
            "/api/auth/login",
            json={"username": "api_test_member_1", "password": "MemberPass1!"},
        )
        m1_headers = {"Authorization": f"Bearer {m1_login.json()['access_token']}"}

        chat_res = client.post(
            "/api/chat",
            json={"message": "سلام جرویس، وضعیت چطوره؟"},
            headers=m1_headers,
        )
        assert chat_res.status_code == 200
        body = chat_res.json()
        assert body["channel"] == "web"
        assert body["tier"] == "fast"
        assert body["reply"] == "پاسخ آنلاین از جرویس وب"
        assert len(online_calls) == 1
        assert len(local_calls) == 0
