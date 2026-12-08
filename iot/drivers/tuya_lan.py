"""Local LAN driver for QuixHome/Tuya devices using tinytuya with non-blocking execution."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable
import tinytuya
from config.settings import settings
from core.logger import jarvis_logger
from iot.drivers.base import BaseDeviceDriver


def _default_tuya_device_factory(
    dev_id: str,
    ip: str,
    local_key: str,
    version: float,
    timeout_seconds: float,
) -> Any:
    device = tinytuya.OutletDevice(dev_id, ip, local_key)
    device.set_version(float(version))
    device.set_socketPersistent(False)
    device.set_socketTimeout(timeout_seconds)
    device.set_socketRetryLimit(1)
    return device


class TuyaLanDriver(BaseDeviceDriver):
    """
    Direct LAN driver for QuixHome / Tuya Wi-Fi switches, lights, and plugs.
    Never makes cloud calls; reads local IP and `local_key` from `connection_config_json`
    merged with `settings.TUYA_LOCAL_CONFIG_PATH`.
    """

    driver_type = "tuya_lan"

    def __init__(
        self,
        config_path: Path | str | None = None,
        timeout_seconds: float = 2.5,
        device_factory: Callable[[str, str, str, float, float], Any] | None = None,
    ):
        self.config_path = Path(config_path) if config_path is not None else Path(settings.TUYA_LOCAL_CONFIG_PATH)
        self.timeout_seconds = float(timeout_seconds)
        self._device_factory = device_factory or _default_tuya_device_factory

    def _load_local_config_map(self) -> dict[str, dict[str, Any]]:
        if not self.config_path.exists():
            return {}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            jarvis_logger.bind(path=str(self.config_path), error=str(exc)).warning(
                "Failed to parse TUYA_LOCAL_CONFIG_PATH JSON"
            )
            return {}

        mapping: dict[str, dict[str, Any]] = {}
        if isinstance(raw, dict):
            for key, entry in raw.items():
                if isinstance(entry, dict):
                    mapping[str(key)] = dict(entry)
        elif isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                for id_field in ("device_key", "id", "dev_id", "name"):
                    if entry.get(id_field):
                        mapping[str(entry[id_field])] = dict(entry)
                        break
        return mapping

    def _resolve_connection_params(self, device: dict[str, Any]) -> dict[str, Any]:
        cfg = dict(device.get("connection_config_json") or {})
        local_map = self._load_local_config_map()
        dev_key = str(device.get("device_key") or "")
        dev_id_hint = str(cfg.get("dev_id") or cfg.get("id") or dev_key)
        file_cfg = local_map.get(dev_key) or local_map.get(dev_id_hint) or {}
        merged = {**file_cfg, **cfg}

        dev_id = str(merged.get("dev_id") or merged.get("id") or "").strip()
        ip = str(merged.get("ip") or merged.get("address") or "").strip()
        local_key = str(merged.get("local_key") or merged.get("key") or "").strip()
        version = float(merged.get("version", 3.3))
        dps_switch = str(merged.get("dps_switch", "1"))

        return {
            "dev_id": dev_id,
            "ip": ip,
            "local_key": local_key,
            "version": version,
            "dps_switch": dps_switch,
        }

    @staticmethod
    def _parse_power_flag(desired_state: dict[str, Any]) -> bool | None:
        if "power" in desired_state:
            raw = desired_state["power"]
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                lower = raw.strip().lower()
                if lower in {"on", "true", "1"}:
                    return True
                if lower in {"off", "false", "0"}:
                    return False
        if "on" in desired_state and isinstance(desired_state["on"], bool):
            return desired_state["on"]
        return None

    def _sync_get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        params = self._resolve_connection_params(device)
        current_state = dict(device.get("state_json") or {})
        if not params["dev_id"] or not params["ip"] or not params["local_key"]:
            return {
                "success": False,
                "is_online": False,
                "state": current_state,
                "error": "Missing Tuya LAN dev_id, ip, or local_key configuration",
            }
        try:
            tuya_dev = self._device_factory(
                params["dev_id"],
                params["ip"],
                params["local_key"],
                params["version"],
                self.timeout_seconds,
            )
            res = tuya_dev.status()
            if not isinstance(res, dict) or "Error" in res:
                return {
                    "success": False,
                    "is_online": False,
                    "state": current_state,
                    "error": str(res.get("Error", "Device unreachable")) if isinstance(res, dict) else "Invalid response",
                }
            dps = res.get("dps") if isinstance(res.get("dps"), dict) else {}
            switch_dps = params["dps_switch"]
            next_state = dict(current_state)
            if switch_dps in dps:
                next_state["power"] = "on" if bool(dps[switch_dps]) else "off"
            next_state["dps"] = dps
            return {
                "success": True,
                "is_online": True,
                "state": next_state,
            }
        except Exception as exc:
            return {
                "success": False,
                "is_online": False,
                "state": current_state,
                "error": str(exc),
            }

    def _sync_set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        params = self._resolve_connection_params(device)
        current_state = dict(device.get("state_json") or {})
        if not params["dev_id"] or not params["ip"] or not params["local_key"]:
            return {
                "success": False,
                "is_online": False,
                "state": current_state,
                "error": "Missing Tuya LAN dev_id, ip, or local_key configuration",
            }

        power_bool = self._parse_power_flag(desired_state)
        dps_index = int(params["dps_switch"]) if params["dps_switch"].isdigit() else 1

        try:
            tuya_dev = self._device_factory(
                params["dev_id"],
                params["ip"],
                params["local_key"],
                params["version"],
                self.timeout_seconds,
            )
            if power_bool is not None:
                res = tuya_dev.turn_on(switch=dps_index) if power_bool else tuya_dev.turn_off(switch=dps_index)
            elif isinstance(desired_state.get("dps"), dict):
                res = tuya_dev.set_multiple_values(desired_state["dps"])
            else:
                return {
                    "success": False,
                    "is_online": bool(device.get("is_online")),
                    "state": current_state,
                    "error": "Unsupported desired_state payload for TuyaLanDriver",
                }

            if isinstance(res, dict) and "Error" in res:
                return {
                    "success": False,
                    "is_online": False,
                    "state": current_state,
                    "error": str(res["Error"]),
                }

            next_state = dict(current_state)
            if power_bool is not None:
                next_state["power"] = "on" if power_bool else "off"
            if isinstance(desired_state.get("dps"), dict):
                next_state["dps"] = {**(next_state.get("dps") or {}), **desired_state["dps"]}
            return {
                "success": True,
                "is_online": True,
                "state": next_state,
            }
        except Exception as exc:
            return {
                "success": False,
                "is_online": False,
                "state": current_state,
                "error": str(exc),
            }

    async def get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self._sync_get_state, device)

    async def set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self._sync_set_state, device, desired_state)

    async def health_check(self, device: dict[str, Any]) -> dict[str, Any]:
        state_res = await self.get_state(device)
        return {
            "healthy": bool(state_res.get("success")),
            "is_online": bool(state_res.get("is_online")),
            "error": state_res.get("error"),
        }
