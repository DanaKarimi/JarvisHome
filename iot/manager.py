"""SmartHomeManager coordinating modular LAN drivers, autonomy_mode rules, logs, and Socket.IO broadcasts."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from core.logger import jarvis_logger
from iot.drivers.base import BaseDeviceDriver
from iot.drivers.presence_hook import PresenceHookDriver, TabletLockBridgeDriver
from iot.drivers.tuya_lan import TuyaLanDriver
from iot.drivers.wifi_tv import WifiTvDriver
from memory.database import DatabaseManager


def _serialize_device(device: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe device dict strictly excluding backend connection_config_json."""
    out: dict[str, Any] = {}
    for key, val in device.items():
        if key == "connection_config_json":
            continue
        out[key] = val.isoformat() if isinstance(val, datetime) else val
    return out


class SmartHomeManager:
    """
    Coordinates smart home device drivers, enforces per-device `autonomy_mode`
    (`autonomous` vs `observe_only`), logs every state change into `device_state_logs`,
    and broadcasts `device_state_updated` events over Socket.IO.
    """

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        sio: Any = None,
        drivers: dict[str, BaseDeviceDriver] | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.sio = sio
        self.drivers: dict[str, BaseDeviceDriver] = {
            "tuya_lan": TuyaLanDriver(),
            "wifi_tv": WifiTvDriver(),
            "presence_hook": PresenceHookDriver(),
            "tablet_lock_bridge": TabletLockBridgeDriver(),
        }
        if drivers:
            self.drivers.update(drivers)

    def register_driver(self, driver: BaseDeviceDriver) -> None:
        self.drivers[driver.driver_type] = driver

    def get_driver(self, driver_type: str) -> BaseDeviceDriver:
        key = driver_type.strip().lower()
        if key not in self.drivers:
            raise KeyError(f"No IoT driver registered for driver_type='{driver_type}'")
        return self.drivers[key]

    async def _emit_device_update(self, device: dict[str, Any], trigger_source: str) -> None:
        if self.sio is None:
            return
        payload = {
            **_serialize_device(device),
            "trigger_source": trigger_source,
        }
        await self.sio.emit("device_state_updated", payload)

    async def control_device(
        self,
        device_key: str,
        desired_state: dict[str, Any],
        trigger_source: str = "user",
        allow_observe_only_override: bool = False,
    ) -> dict[str, Any]:
        """
        Apply `desired_state` to `device_key`.
        - Strictly blocks `trigger_source='jarvis_auto'` (and unconfirmed toggles) on `observe_only` devices.
        - Logs state transition in `device_state_logs` and broadcasts `device_state_updated` over Socket.IO.
        """
        device = self.db.get_iot_device(device_key, include_connection_config=True)
        if not device:
            raise KeyError(f"IoT device '{device_key}' not found")

        autonomy_mode = str(device.get("autonomy_mode") or "autonomous").strip().lower()
        src = trigger_source.strip().lower()

        if autonomy_mode == "observe_only":
            if src == "jarvis_auto" or not allow_observe_only_override:
                jarvis_logger.bind(
                    device_key=device_key,
                    autonomy_mode=autonomy_mode,
                    trigger_source=src,
                ).warning("Blocked automated/non-overridden control on observe_only device")
                raise PermissionError(
                    f"Device '{device_key}' is configured as 'observe_only' and cannot be toggled automatically."
                )

        driver = self.get_driver(device["driver_type"])
        prev_state = dict(device.get("state_json") or {})
        res = await driver.set_state(device, desired_state)

        new_state = dict(res.get("state") or prev_state)
        is_online = bool(res.get("is_online", device.get("is_online")))
        updated = self.db.update_iot_device_state(
            device_key=device["device_key"],
            state_json=new_state,
            is_online=is_online,
        )
        assert updated is not None

        if res.get("success"):
            self.db.insert_device_state_log(
                device_key=device["device_key"],
                category=device["category"],
                room=device.get("room"),
                previous_state_json=prev_state,
                new_state_json=new_state,
                trigger_source=src,
            )
            await self._emit_device_update(updated, trigger_source=src)

        return {
            "success": bool(res.get("success")),
            "device": _serialize_device(updated),
            "error": res.get("error"),
        }

    async def refresh_device_state(
        self,
        device_key: str,
        trigger_source: str = "physical_or_external",
    ) -> dict[str, Any]:
        """Poll current state via the device driver and log any external/physical state change."""
        device = self.db.get_iot_device(device_key, include_connection_config=True)
        if not device:
            raise KeyError(f"IoT device '{device_key}' not found")

        driver = self.get_driver(device["driver_type"])
        prev_state = dict(device.get("state_json") or {})
        res = await driver.get_state(device)
        new_state = dict(res.get("state") or prev_state)
        is_online = bool(res.get("is_online", False))

        updated = self.db.update_iot_device_state(
            device_key=device["device_key"],
            state_json=new_state,
            is_online=is_online,
        )
        assert updated is not None

        if new_state != prev_state or bool(device.get("is_online")) != is_online:
            self.db.insert_device_state_log(
                device_key=device["device_key"],
                category=device["category"],
                room=device.get("room"),
                previous_state_json=prev_state,
                new_state_json=new_state,
                trigger_source=trigger_source,
            )
            await self._emit_device_update(updated, trigger_source=trigger_source)

        return {
            "success": bool(res.get("success")),
            "device": _serialize_device(updated),
            "error": res.get("error"),
        }

    async def ingest_external_state(
        self,
        device_key: str,
        new_state: dict[str, Any],
        is_online: bool = True,
        trigger_source: str = "sensor",
    ) -> dict[str, Any]:
        """
        Update state and log transition for passive sensors or external physical switches
        (including `observe_only` devices).
        """
        device = self.db.get_iot_device(device_key, include_connection_config=False)
        if not device:
            raise KeyError(f"IoT device '{device_key}' not found")

        prev_state = dict(device.get("state_json") or {})
        updated = self.db.update_iot_device_state(
            device_key=device["device_key"],
            state_json=new_state,
            is_online=is_online,
        )
        assert updated is not None

        self.db.insert_device_state_log(
            device_key=device["device_key"],
            category=device["category"],
            room=device.get("room"),
            previous_state_json=prev_state,
            new_state_json=new_state,
            trigger_source=trigger_source,
        )
        await self._emit_device_update(updated, trigger_source=trigger_source)
        return _serialize_device(updated)
