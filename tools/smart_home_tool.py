"""Auto-discovered SmartHomeTool allowing Jarvis to inspect rooms/devices, control actuators, and query routines."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from typing import Any
from core.guardrails import ApprovalRequiredResponse, GuardrailManager, SafetyLevel
from iot.manager import SmartHomeManager, _serialize_device
from iot.pattern_discovery import PatternDiscoveryEngine
from memory.database import DatabaseManager
from tools.base import BaseTool


def _run_coro_sync(coro: Any) -> Any:
    """Run an async coroutine cleanly whether inside an active event loop or sync context."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class SmartHomeTool(BaseTool):
    """
    Auto-discovered plug-and-play tool for querying smart home states, controlling
    LAN devices (with observe_only and Red-Light lock protections), and reviewing
    learned household routines across Telegram, CLI, and Web Chat.
    """

    name = "smart_home_tool"
    description = (
        "Query room/device states, toggle smart home lights/switches, or inspect/discover learned routines."
    )
    safety_level = SafetyLevel.GREEN

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        smart_home: SmartHomeManager | None = None,
        pattern_engine: PatternDiscoveryEngine | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.smart_home = smart_home or SmartHomeManager(db_manager=self.db)
        self.pattern_engine = pattern_engine or PatternDiscoveryEngine(db_manager=self.db)
        self.guardrails = GuardrailManager(db_manager=self.db)

    def _find_matching_device(
        self,
        device_key: str | None = None,
        room: str | None = None,
        category: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any] | None:
        if device_key:
            return self.db.get_iot_device(device_key, include_connection_config=False)

        devices = self.db.list_iot_devices(room=room, category=category, include_connection_config=False)
        if query:
            q_lower = query.lower()
            for dev in devices:
                if dev["device_key"].lower() in q_lower or dev["name"].lower() in q_lower:
                    return dev
            for dev in devices:
                if dev.get("room") and dev["room"].lower() in q_lower:
                    return dev
        return devices[0] if len(devices) == 1 else (devices[0] if devices and (room or category) else None)

    def execute(
        self,
        user_id: int,
        action: str = "status",
        **kwargs: Any,
    ) -> dict[str, Any] | ApprovalRequiredResponse:
        act = (action or "status").strip().lower()
        room = kwargs.get("room")
        category = kwargs.get("category")
        query = str(kwargs.get("query") or "")

        if act == "query" and query:
            q_lower = query.lower()
            if any(k in q_lower for k in ("routine", "habit", "pattern")):
                act = "routines"
            elif any(k in q_lower for k in ("turn on", "switch on", "enable", "power on", "unlock")):
                act = "control"
                kwargs.setdefault("power", "on")
            elif any(k in q_lower for k in ("turn off", "switch off", "disable", "power off", "lock")):
                act = "control"
                kwargs.setdefault("power", "off")
            else:
                act = "status"

        if act == "status":
            devices = self.db.list_iot_devices(room=room, category=category, include_connection_config=False)
            if not devices and query:
                all_devs = self.db.list_iot_devices(include_connection_config=False)
                q_lower = query.lower()
                matched = [
                    d for d in all_devs
                    if (d.get("room") and d["room"].lower() in q_lower)
                    or d["name"].lower() in q_lower
                    or d["device_key"].lower() in q_lower
                ]
                devices = matched or all_devs

            serialized = [_serialize_device(d) for d in devices]
            if not serialized:
                summary = "No smart home devices registered yet."
            else:
                lines = [
                    f"- {d['name']} ({d['device_key']}, room={d.get('room') or 'unassigned'}, "
                    f"mode={d['autonomy_mode']}, online={d['is_online']}, state={d['state_json']})"
                    for d in serialized
                ]
                summary = f"Smart Home Devices ({len(serialized)}):\n" + "\n".join(lines)
            return {
                "status": "ok",
                "action": "status",
                "devices": serialized,
                "summary": summary,
            }

        if act == "routines":
            if kwargs.get("discover"):
                self.pattern_engine.discover_patterns()
            routines = self.db.list_learned_routines(status=kwargs.get("status"))
            if not routines:
                summary = "No learned household routines discovered yet."
            else:
                lines = [
                    f"- #{r['id']} [{r['status']}] {r['title']} "
                    f"(confidence={r['confidence']:.2f}, evidence={r['evidence_count']})"
                    for r in routines
                ]
                summary = f"Learned Routines ({len(routines)}):\n" + "\n".join(lines)
            return {
                "status": "ok",
                "action": "routines",
                "routines": routines,
                "summary": summary,
            }

        if act == "control":
            device = self._find_matching_device(
                device_key=kwargs.get("device_key"),
                room=room,
                category=category,
                query=query,
            )
            if not device:
                return {
                    "status": "error",
                    "action": "control",
                    "summary": "Matching smart home device not found.",
                }

            desired_state = dict(kwargs.get("desired_state") or {})
            if not desired_state and "power" in kwargs:
                desired_state = {"power": str(kwargs["power"]).lower()}
            if not desired_state:
                raise ValueError("'desired_state' or 'power' is required for SmartHomeTool action='control'")

            # Red-Light guardrail for sensitive lock actuators
            if device.get("category") == "lock":
                action_str = (
                    f"iot_control:{device['device_key']}:{json.dumps(desired_state, sort_keys=True)}"
                )
                return self.guardrails.create_pending_approval(
                    user_id=user_id,
                    action=action_str,
                    reason="Smart lock actuation via SmartHomeTool requires explicit Red-Light approval.",
                )

            trigger_source = str(kwargs.get("trigger_source") or "user")
            allow_override = bool(kwargs.get("allow_observe_only_override", False))
            res = _run_coro_sync(
                self.smart_home.control_device(
                    device_key=device["device_key"],
                    desired_state=desired_state,
                    trigger_source=trigger_source,
                    allow_observe_only_override=allow_override,
                )
            )
            dev_out = res.get("device") or _serialize_device(device)
            summary = (
                f"Updated {dev_out['name']} ({dev_out['device_key']}) -> {dev_out['state_json']}"
                if res.get("success")
                else f"Failed to control {dev_out['name']}: {res.get('error')}"
            )
            return {
                "status": "ok" if res.get("success") else "error",
                "action": "control",
                **res,
                "summary": summary,
            }

        raise ValueError(f"Unsupported SmartHomeTool action: {action!r}")
