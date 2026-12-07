from abc import ABC, abstractmethod
from typing import Any
from core.guardrails import SafetyLevel


class BaseTool(ABC):
    """
    Abstract base class for all plug-and-play Jarvis tools.
    """

    name: str = "base_tool"
    description: str = "Abstract base tool"
    safety_level: SafetyLevel = SafetyLevel.GREEN

    @abstractmethod
    def execute(self, user_id: int, **kwargs: Any) -> Any:
        """Executes the tool strictly scoped to the provided user_id."""
        raise NotImplementedError
