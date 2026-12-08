"""Brand-agnostic Wi-Fi TV LAN state monitor probing common Smart TV ports."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable
from iot.drivers.base import BaseDeviceDriver

DEFAULT_SMART_TV_PORTS: tuple[int, ...] = (8001, 8002, 8080, 3000, 55000)


async def _default_tcp_port_probe(ip: str, port: int, timeout_seconds: float) -> bool:
    try:
        conn = asyncio.open_connection(ip, port)
        reader, writer = await asyncio.wait_for(conn, timeout=timeout_seconds)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        del reader
        return True
    except (OSError, asyncio.TimeoutError):
        return False


class WifiTvDriver(BaseDeviceDriver):
    """
    Brand-agnostic LAN state monitor for Wi-Fi Smart TVs (Samsung/LG/Sony/Android TV).
    Probes common Smart TV ports concurrently with fast timeouts so any TV on Wi-Fi
    reports power=on / power=off without vendor cloud lock-in.
    """

    driver_type = "wifi_tv"

    def __init__(
        self,
        probe_timeout: float = 0.6,
        port_prober: Callable[[str, int, float], Awaitable[bool]] | None = None,
        control_callback: Callable[[dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    ):
        self.probe_timeout = float(probe_timeout)
        self._port_prober = port_prober or _default_tcp_port_probe
        self._control_callback = control_callback

    @staticmethod
    def _resolve_target(device: dict[str, Any]) -> tuple[str, list[int]]:
        cfg = dict(device.get("connection_config_json") or {})
        ip = str(cfg.get("ip") or cfg.get("host") or "").strip()
        raw_ports = cfg.get("ports")
        if isinstance(raw_ports, list) and raw_ports:
            ports = [int(p) for p in raw_ports if str(p).isdigit()]
        else:
            ports = list(DEFAULT_SMART_TV_PORTS)
        return ip, ports

    async def get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        ip, ports = self._resolve_target(device)
        current_state = dict(device.get("state_json") or {})
        if not ip:
            return {
                "success": False,
                "is_online": False,
                "state": {**current_state, "power": "off"},
                "error": "Missing Wi-Fi TV LAN IP/host configuration",
            }

        checks = [self._port_prober(ip, port, self.probe_timeout) for port in ports]
        results = await asyncio.gather(*checks, return_exceptions=True)

        open_ports = [
            port
            for port, ok in zip(ports, results)
            if ok is True
        ]
        if open_ports:
            return {
                "success": True,
                "is_online": True,
                "state": {
                    **current_state,
                    "power": "on",
                    "active_port": open_ports[0],
                    "open_ports": open_ports,
                },
            }

        return {
            "success": True,
            "is_online": False,
            "state": {
                "power": "off",
            },
        }

    async def set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        if self._control_callback is not None:
            return await self._control_callback(device, desired_state)

        latest = await self.get_state(device)
        return {
            "success": False,
            "is_online": bool(latest.get("is_online")),
            "state": latest.get("state") or dict(device.get("state_json") or {}),
            "error": (
                "Wi-Fi TV driver operates as a passive LAN state monitor unless "
                "a control callback is configured"
            ),
        }

    async def health_check(self, device: dict[str, Any]) -> dict[str, Any]:
        state_res = await self.get_state(device)
        return {
            "healthy": bool(state_res.get("success")),
            "is_online": bool(state_res.get("is_online")),
            "state": state_res.get("state"),
            "error": state_res.get("error"),
        }
