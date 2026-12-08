"""Passive event/state hook drivers for occupancy sensors and tablet notification bridges."""

from __future__ import annotations

from typing import Any
from iot.drivers.base import BaseDeviceDriver


class PresenceHookDriver(BaseDeviceDriver):
    """Extensible state ingestion hook for future room occupancy / BLE / mmWave sensors."""

    driver_type = "presence_hook"

    async def get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        return {
            "success": True,
            "is_online": bool(device.get("is_online", False)),
            "state": dict(device.get("state_json") or {}),
        }

    async def set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        return {
            "success": False,
            "is_online": bool(device.get("is_online", False)),
            "state": dict(device.get("state_json") or {}),
            "error": "PresenceHookDriver is read/ingest-only; push sensor updates via SmartHomeManager.ingest_external_state",
        }

    async def health_check(self, device: dict[str, Any]) -> dict[str, Any]:
        return {
            "healthy": True,
            "is_online": bool(device.get("is_online", False)),
        }


class TabletLockBridgeDriver(BaseDeviceDriver):
    """State hook representing locks monitored via Android Tablet NotificationListener bridge."""

    driver_type = "tablet_lock_bridge"

    async def get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        return {
            "success": True,
            "is_online": bool(device.get("is_online", True)),
            "state": dict(device.get("state_json") or {}),
        }

    async def set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        return {
            "success": False,
            "is_online": bool(device.get("is_online", True)),
            "state": dict(device.get("state_json") or {}),
            "error": "TabletLockBridgeDriver is observe/bridge-only unless a direct lock actuator is configured",
        }

    async def health_check(self, device: dict[str, Any]) -> dict[str, Any]:
        return {
            "healthy": True,
            "is_online": bool(device.get("is_online", True)),
        }
