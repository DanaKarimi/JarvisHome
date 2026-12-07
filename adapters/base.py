from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from core.orchestrator import JarvisOrchestrator, OrchestratorResponse


class BaseAdapter(ABC):
    """
    Abstract Channel Adapter:
    Defines how any frontend (CLI, Telegram, or future custom mobile app) sends user
    inputs to `JarvisOrchestrator` and renders `OrchestratorResponse`.
    """

    channel_name: str = "base"

    def __init__(self, orchestrator: JarvisOrchestrator | None = None):
        self.orchestrator = orchestrator or JarvisOrchestrator()

    @abstractmethod
    def send_message(
        self,
        user_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        request_voice_reply: bool = False,
    ) -> Any:
        """Dispatches a user message/attachment through the adapter and returns the formatted result."""
        raise NotImplementedError

    @abstractmethod
    def render_response(self, response: OrchestratorResponse) -> Any:
        """Renders an OrchestratorResponse into the channel-specific representation."""
        raise NotImplementedError
