"""Phase 2 verification suite: Modular IoT Drivers, Pattern Discovery, Anomaly Guard, & SmartHomeTool."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any
from fastapi.testclient import TestClient
import pytest
import socketio
from api.auth import create_access_token, hash_password
from api.server import create_fastapi_app
from brain.router import BrainRouter
from config.settings import settings
from core.guardrails import ApprovalRequiredResponse
from iot.anomaly_detector import HouseholdAnomalyDetector
from iot.drivers.tuya_lan import TuyaLanDriver
from iot.drivers.wifi_tv import WifiTvDriver
from iot.manager import SmartHomeManager
from iot.pattern_discovery import PatternDiscoveryEngine
from memory.database import DatabaseManager
from memory.memory_manager import MemoryManager
from proactive.heartbeat import CognitiveHeartbeat
from tools.registry import ToolRegistry
from tools.smart_home_tool import SmartHomeTool


@pytest.fixture(scope="module")
def iot_env():
    """Initialize schema, create an isolated test admin + member, and clean up afterwards."""
    db = DatabaseManager()
    db.init_db()

    def _cleanup() -> None:
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM learned_routines WHERE pattern_key LIKE '%iot_test_%' OR pattern_key LIKE '%com.iottest.%' OR pattern_key LIKE '%smart_lock%';")
                cur.execute("DELETE FROM device_state_logs WHERE device_key LIKE 'iot_test_%';")
                cur.execute("DELETE FROM iot_devices WHERE device_key LIKE 'iot_test_%';")
                cur.execute("DELETE FROM household_events WHERE package_name LIKE 'com.iottest.%';")
                cur.execute("DELETE FROM users WHERE username LIKE 'iot_test_%';")

    _cleanup()

    admin_user = db.create_user(
        username="iot_test_admin",
        display_name="IoT Admin",
        persona={"tone": "direct"},
    )
    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET password_hash = %s, role = 'admin', is_approved = TRUE WHERE id = %s;",
                (hash_password("AdminPass123!"), admin_user["id"]),
            )
    admin_user = db.get_user(admin_user["id"])
    assert admin_user is not None

    member_user = db.create_user(
        username="iot_test_member",
        display_name="IoT Member",
        persona={"tone": "friendly"},
    )
    assert member_user is not None

    try:
        yield db, admin_user, member_user
    finally:
        _cleanup()


@pytest.mark.asyncio
async def test_a_modular_drivers_tuya_wifi_tv_and_observe_only_guardrail(
    iot_env: tuple[DatabaseManager, dict[str, Any], dict[str, Any]],
    tmp_path: Path,
):
    """
    Verify:
    - TuyaLanDriver resolves local config from TUYA_LOCAL_CONFIG_PATH and runs non-blocking control/status,
      while gracefully returning offline metadata on socket failures.
    - WifiTvDriver probes smart TV ports brand-agnostically (`power=on` / `power=off`).
    - SmartHomeManager blocks `jarvis_auto` toggles on `observe_only` devices (`PermissionError`)
      while still ingesting passive state logs and broadcasting `device_state_updated`.
    """
    db, _, _ = iot_env

    # 1. Local Tuya config file (git-ignored pattern)
    cfg_file = tmp_path / "tuya_devices.json"
    cfg_file.write_text(
        json.dumps(
            {
                "iot_test_living_light": {
                    "id": "bf_test_dev_1",
                    "ip": "127.0.0.1",
                    "local_key": "dummy_local_key_only",
                    "version": 3.4,
                }
            }
        ),
        encoding="utf-8",
    )

    tuya_calls: list[tuple[str, Any]] = []

    class FakeTuyaDevice:
        def __init__(self, online: bool = True):
            self.online = online

        def status(self):
            tuya_calls.append(("status", self.online))
            if not self.online:
                return {"Error": "Network Error: Device Unreachable"}
            return {"dps": {"1": True}}

        def turn_on(self, switch: int = 1):
            tuya_calls.append(("turn_on", switch))
            return {"dps": {str(switch): True}}

        def turn_off(self, switch: int = 1):
            tuya_calls.append(("turn_off", switch))
            return {"dps": {str(switch): False}}

    online_flag = {"ok": True}

    def fake_factory(dev_id: str, ip: str, local_key: str, version: float, timeout: float):
        assert dev_id == "bf_test_dev_1"
        assert local_key == "dummy_local_key_only"
        assert version == 3.4
        return FakeTuyaDevice(online=online_flag["ok"])

    tuya_driver = TuyaLanDriver(config_path=cfg_file, device_factory=fake_factory)

    # 2. Brand-agnostic WifiTvDriver with mock port prober
    tv_open_ports = {8001}

    async def fake_port_prober(ip: str, port: int, timeout: float) -> bool:
        return port in tv_open_ports

    tv_driver = WifiTvDriver(port_prober=fake_port_prober)

    # Spy Socket.IO server
    emitted: list[tuple[str, Any]] = []

    class SpySio:
        async def emit(self, event: str, data: Any = None, **kwargs: Any):
            emitted.append((event, data))

    manager = SmartHomeManager(
        db_manager=db,
        sio=SpySio(),
        drivers={
            "tuya_lan": tuya_driver,
            "wifi_tv": tv_driver,
        },
    )

    # Seed autonomous living room light, observe_only bathroom light, and living room TV
    db.upsert_iot_device(
        device_key="iot_test_living_light",
        name="Living Room Light",
        room="Living Room",
        category="light",
        driver_type="tuya_lan",
        autonomy_mode="autonomous",
        state_json={"power": "off"},
    )
    db.upsert_iot_device(
        device_key="iot_test_bathroom_light",
        name="Bathroom Sensor Light",
        room="Bathroom",
        category="light",
        driver_type="tuya_lan",
        autonomy_mode="observe_only",
        connection_config_json={"id": "bf_bath_1", "ip": "127.0.0.1", "local_key": "dummy_bath_key"},
        state_json={"power": "off"},
    )
    db.upsert_iot_device(
        device_key="iot_test_living_tv",
        name="Living Room Smart TV",
        room="Living Room",
        category="tv",
        driver_type="wifi_tv",
        autonomy_mode="observe_only",
        connection_config_json={"ip": "127.0.0.1"},
        state_json={"power": "off"},
    )

    # Control autonomous living light -> succeeds, logs to device_state_logs, emits Socket.IO update
    ctrl_res = await manager.control_device(
        device_key="iot_test_living_light",
        desired_state={"power": "on"},
        trigger_source="user",
    )
    assert ctrl_res["success"] is True
    assert ctrl_res["device"]["state_json"]["power"] == "on"
    assert "connection_config_json" not in ctrl_res["device"]
    assert any(ev == "device_state_updated" and d["device_key"] == "iot_test_living_light" for ev, d in emitted)

    # Offline Tuya device fails gracefully without exception
    online_flag["ok"] = False
    offline_poll = await manager.refresh_device_state("iot_test_living_light")
    assert offline_poll["success"] is False
    assert offline_poll["device"]["is_online"] is False
    online_flag["ok"] = True

    # WifiTvDriver reports power=on when port 8001 responds, power=off when all ports closed
    tv_poll_on = await manager.refresh_device_state("iot_test_living_tv")
    assert tv_poll_on["device"]["is_online"] is True
    assert tv_poll_on["device"]["state_json"]["power"] == "on"
    assert tv_poll_on["device"]["state_json"]["active_port"] == 8001

    tv_open_ports.clear()
    tv_poll_off = await manager.refresh_device_state("iot_test_living_tv")
    assert tv_poll_off["device"]["is_online"] is False
    assert tv_poll_off["device"]["state_json"]["power"] == "off"

    # observe_only guardrail: jarvis_auto MUST raise PermissionError
    with pytest.raises(PermissionError, match="observe_only"):
        await manager.control_device(
            device_key="iot_test_bathroom_light",
            desired_state={"power": "on"},
            trigger_source="jarvis_auto",
        )

    # Passive external sensor update on observe_only device still updates & logs cleanly
    ingested_bath = await manager.ingest_external_state(
        device_key="iot_test_bathroom_light",
        new_state={"power": "on"},
        is_online=True,
        trigger_source="sensor",
    )
    assert ingested_bath["state_json"]["power"] == "on"
    logs = db.list_device_state_logs(device_key="iot_test_bathroom_light", limit=5)
    assert len(logs) >= 1
    assert logs[0]["trigger_source"] == "sensor"


def test_b_pattern_discovery_uses_local_ollama_without_hardcoded_rules(
    iot_env: tuple[DatabaseManager, dict[str, Any], dict[str, Any]],
):
    """
    Verify PatternDiscoveryEngine:
    - Mines recurring co-occurrence logs (`smart_lock` -> `iot_test_living_light: on`)
      from DB history with zero hardcoded scenario rules.
    - Summarizes via BrainRouter with `task_type='routine_classification'` -> Local Ollama ONLY
      (zero online LLM calls).
    - Skips `observe_only` devices (`iot_test_bathroom_light`).
    - Proposed routine can be approved via REST endpoint `/api/iot/routines/{id}/respond`.
    """
    db, admin_user, _ = iot_env
    base_time = datetime.now(timezone.utc) - timedelta(days=2)

    # Seed 4 episodes where smart_lock is followed 3 minutes later by living_light -> on
    # AND bathroom_light (observe_only) -> on
    for i in range(4):
        ep_ts = base_time + timedelta(hours=i * 6)
        db.create_household_event(
            source_app="QuixHome",
            package_name="com.iottest.lock",
            title="Front Door Lock",
            body="Unlocked by resident",
            event_type="smart_lock",
            created_at=ep_ts,
        )
        db.insert_device_state_log(
            device_key="iot_test_living_light",
            category="light",
            room="Living Room",
            previous_state_json={"power": "off"},
            new_state_json={"power": "on"},
            trigger_source="user",
            created_at=ep_ts + timedelta(minutes=3),
        )
        db.insert_device_state_log(
            device_key="iot_test_bathroom_light",
            category="light",
            room="Bathroom",
            previous_state_json={"power": "off"},
            new_state_json={"power": "on"},
            trigger_source="physical_or_external",
            created_at=ep_ts + timedelta(minutes=2),
        )

    online_calls: list[Any] = []
    local_calls: list[tuple[str, str]] = []

    def spy_online(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        online_calls.append((tier, model))
        return "online"

    def spy_local(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        local_calls.append((tier, model))
        return json.dumps(
            {
                "title": "Welcome Home Living Room Lighting",
                "description": "Turn on Living Room Light after Front Door unlock.",
            }
        )

    mm = MemoryManager(db_manager=db)
    brain = BrainRouter(memory_manager=mm, llm_caller=spy_online, local_llm_caller=spy_local)
    engine = PatternDiscoveryEngine(db_manager=db, brain_router=brain)

    discovered = engine.discover_patterns(min_evidence=3, min_confidence=0.7)
    assert len(online_calls) == 0, "PatternDiscoveryEngine must NEVER consume online API tokens!"
    assert len(local_calls) >= 1
    assert all(model == settings.LOCAL_MODEL for _, model in local_calls)

    living_routines = [
        r for r in discovered if r["suggested_action_json"].get("device_key") == "iot_test_living_light"
    ]
    bath_routines = [
        r for r in discovered if r["suggested_action_json"].get("device_key") == "iot_test_bathroom_light"
    ]
    assert len(living_routines) >= 1
    assert bath_routines == [], "observe_only devices must never be proposed for autonomous actuation!"

    routine = living_routines[0]
    assert routine["status"] == "proposed"
    assert routine["evidence_count"] >= 4
    assert routine["confidence"] >= 0.7

    # Also test periodic CognitiveHeartbeat hook does not error
    hb = CognitiveHeartbeat(memory_manager=mm, brain_router=brain, pattern_engine=engine)
    hb.run_tick(user_id=admin_user["id"])

    # Approve via FastAPI endpoint
    app = create_fastapi_app(pattern_engine=engine)
    token = create_access_token(
        user_id=admin_user["id"],
        username=admin_user["username"],
        role="admin",
    )
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        listed = client.get("/api/iot/routines?status=proposed", headers=headers)
        assert listed.status_code == 200
        assert any(r["id"] == routine["id"] for r in listed.json()["routines"])

        approved_res = client.post(
            f"/api/iot/routines/{routine['id']}/respond",
            json={"decision": "approve"},
            headers=headers,
        )
        assert approved_res.status_code == 200
        assert approved_res.json()["routine"]["status"] == "approved"


def test_c_anomaly_detector_lock_red_light_and_config_isolation(
    iot_env: tuple[DatabaseManager, dict[str, Any], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
):
    """
    Verify:
    - HouseholdAnomalyDetector builds empirical 24h baseline (6 normal events around 14:00 UTC),
      then flags an off-pattern smart lock event at 03:00 UTC when TV is off (`household_anomaly`),
      while suppressing false alarms if TV is actively on.
    - GET /api/iot/devices strips `connection_config_json` (no local_key leak).
    - POST /api/iot/devices/{lock_key}/control triggers Red-Light ApprovalRequest instead of direct toggle.
    """
    db, admin_user, member_user = iot_env
    monkeypatch.setattr(settings, "TABLET_BRIDGE_TOKEN", "iot_test_tablet_token_val")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test_phase2_iot_jwt_secret_key_32bytes_min")

    # Seed 6 historical smart_lock events centered around 14:00 UTC (no 03:00 UTC events)
    base_day = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)
    for d_idx in range(6):
        db.create_household_event(
            source_app="QuixHome",
            package_name="com.iottest.baseline",
            title="Front Door Lock",
            body="Afternoon arrival unlock",
            event_type="smart_lock",
            created_at=base_day + timedelta(days=d_idx),
        )

    # Seed sensitive lock device in iot_devices
    db.upsert_iot_device(
        device_key="iot_test_front_lock",
        name="Front Door Smart Lock",
        room="Entryway",
        category="lock",
        driver_type="tablet_lock_bridge",
        autonomy_mode="autonomous",
        connection_config_json={"local_key": "SUPER_SECRET_TUYA_KEY"},
        state_json={"locked": True},
        is_online=True,
    )

    sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
    emitted: list[tuple[str, Any, Any]] = []
    orig_emit = sio.emit

    async def spy_emit(event: str, data: Any = None, **kwargs: Any):
        emitted.append((event, data, kwargs))
        return await orig_emit(event, data, **kwargs)

    monkeypatch.setattr(sio, "emit", spy_emit)

    detector = HouseholdAnomalyDetector(db_manager=db, sio=sio, min_history=5)
    app = create_fastapi_app(sio=sio, anomaly_detector=detector)

    member_token = create_access_token(
        user_id=member_user["id"],
        username=member_user["username"],
        role="member",
    )
    member_headers = {"Authorization": f"Bearer {member_token}"}

    with TestClient(app) as client:
        # 1. GET /api/iot/devices must strip connection_config_json
        devs_res = client.get("/api/iot/devices", headers=member_headers)
        assert devs_res.status_code == 200
        for d in devs_res.json()["devices"]:
            assert "connection_config_json" not in d

        # 2. Control on lock -> triggers Red-Light ApprovalRequest (never executes directly)
        lock_ctrl = client.post(
            "/api/iot/devices/iot_test_front_lock/control",
            json={"desired_state": {"locked": False}},
            headers=member_headers,
        )
        assert lock_ctrl.status_code == 200
        lock_body = lock_ctrl.json()
        assert lock_body["requires_approval"] is True
        assert lock_body["status"] == "pending_approval"
        assert lock_body["approval_request"]["status"] == "pending"

        # 3. PATCH autonomy_mode dynamically without code changes
        patch_res = client.patch(
            "/api/iot/devices/iot_test_living_light",
            json={"room": "Main Lounge", "autonomy_mode": "observe_only"},
            headers=member_headers,
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["device"]["autonomy_mode"] == "observe_only"

        # Attempting automated control after dynamic change -> 409 Conflict
        blocked_res = client.post(
            "/api/iot/devices/iot_test_living_light/control",
            json={"desired_state": {"power": "off"}, "trigger_source": "jarvis_auto"},
            headers=member_headers,
        )
        assert blocked_res.status_code == 409

        # Restore autonomous mode for subsequent checks
        client.patch(
            "/api/iot/devices/iot_test_living_light",
            json={"room": "Living Room", "autonomy_mode": "autonomous"},
            headers=member_headers,
        )

    # 4. Evaluate off-pattern 03:00 UTC event when TV is off -> anomaly detected + emitted to admins
    import asyncio

    off_pattern_ev = db.create_household_event(
        source_app="QuixHome",
        package_name="com.iottest.anomaly",
        title="Front Door Lock",
        body="Unexpected 3 AM door unlock",
        event_type="smart_lock",
        created_at=datetime(2026, 12, 8, 3, 15, tzinfo=timezone.utc),
    )
    anomaly = asyncio.run(detector.evaluate_event(off_pattern_ev))
    assert anomaly is not None
    assert anomaly["event_type"] == "smart_lock"
    assert anomaly["hour_utc"] == 3
    assert any(
        ev == "household_anomaly" and kw.get("room") == "admins"
        for ev, _, kw in emitted
    )

    # 5. If TV is actively ON, contextual occupancy suppresses false anomaly alert
    db.update_iot_device_state("iot_test_living_tv", state_json={"power": "on"}, is_online=True)
    suppressed = asyncio.run(detector.evaluate_event(off_pattern_ev))
    assert suppressed is None


def test_d_smart_home_tool_auto_discovery_and_natural_language(
    iot_env: tuple[DatabaseManager, dict[str, Any], dict[str, Any]],
):
    """
    Verify SmartHomeTool is auto-discovered by ToolRegistry and handles room queries,
    learned routines inspection, and Red-Light lock protection cleanly.
    """
    db, admin_user, _ = iot_env
    registry = ToolRegistry(auto_discover=True)
    tool_names = {t["name"] for t in registry.list_tools()}
    assert "smart_home_tool" in tool_names

    # Query room status
    status_res = registry.execute(
        "smart_home_tool",
        user_id=admin_user["id"],
        action="query",
        query="What is the status of Living Room devices?",
    )
    assert status_res["status"] == "ok"
    assert "Living Room Light" in status_res["summary"]

    # Query learned routines
    routines_res = registry.execute(
        "smart_home_tool",
        user_id=admin_user["id"],
        action="query",
        query="Show learned household routines",
    )
    assert routines_res["status"] == "ok"
    assert len(routines_res["routines"]) >= 1

    # Attempt lock control via SmartHomeTool -> returns ApprovalRequiredResponse (Red-Light)
    tool = SmartHomeTool(db_manager=db)
    lock_res = tool.execute(
        user_id=admin_user["id"],
        action="control",
        device_key="iot_test_front_lock",
        desired_state={"locked": False},
    )
    assert isinstance(lock_res, ApprovalRequiredResponse)
    assert lock_res.requires_approval is True
