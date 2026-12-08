"""Abstract base class for modular local smart home device drivers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseDeviceDriver(ABC):
    """Unified async driver contract for all smart home protocols in Jarvis."""

    driver_type: str = "base"

    @abstractmethod
    async def get_state(self, device: dict[str, Any]) -> dict[str, Any]:
        """Query current state and online reachability for `device`."""
        raise NotImplementedError

    @abstractmethod
    async def set_state(self, device: dict[str, Any], desired_state: dict[str, Any]) -> dict[str, Any]:
        """Apply `desired_state` to `device` and return standardized status dict."""
        raise NotImplementedError

    @abstractmethod
    async def health_check(self, device: dict[str, Any]) -> dict[str, Any]:
        """Perform a fast connectivity/health check for `device`."""
        raise NotImplementedError
