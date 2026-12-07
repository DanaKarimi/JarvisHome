from typing import Any
from core.guardrails import SafetyLevel
from family.handshake import AgentHandshakeManager
from memory.database import DatabaseManager
from tools.base import BaseTool


class HandshakeTool(BaseTool):
    """
    GREEN tool auto-discovered by ToolRegistry:
    Wraps `initiate_handshake`, `respond_to_handshake`, and `list` for controlled
    inter-agent family coordination.
    """

    name = "handshake_tool"
    description = "Initiate, respond to, or list privacy-preserving inter-agent family handshakes."
    safety_level = SafetyLevel.GREEN

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.manager = AgentHandshakeManager(db_manager=db_manager)

    def execute(self, user_id: int, action: str = "list", **kwargs: Any) -> dict[str, Any]:
        act = action.strip().lower()
        if act in {"initiate", "initiate_handshake", "send"}:
            to_user_id = kwargs.get("to_user_id")
            intent = kwargs.get("intent", "general_coordination")
            message = kwargs.get("message")
            if to_user_id is None or not message:
                raise ValueError("'to_user_id' and 'message' are required for handshake_tool action='initiate'")
            result = self.manager.initiate_handshake(
                from_user_id=user_id,
                to_user_id=int(to_user_id),
                intent=str(intent),
                message=str(message),
                priority=str(kwargs.get("priority", "normal")),
            )
            return {"status": "success", "action": "initiate", **result}

        if act in {"respond", "respond_to_handshake", "reply"}:
            handshake_id = kwargs.get("handshake_id")
            reply_text = kwargs.get("reply_text")
            if handshake_id is None or not reply_text:
                raise ValueError("'handshake_id' and 'reply_text' are required for handshake_tool action='respond'")
            result = self.manager.respond_to_handshake(
                handshake_id=int(handshake_id),
                responder_user_id=user_id,
                reply_text=str(reply_text),
                priority=str(kwargs.get("priority", "normal")),
            )
            return {"status": "success", "action": "respond", **result}

        if act == "list":
            handshakes = self.manager.get_handshakes_for_user(
                user_id=user_id,
                status=kwargs.get("status"),
            )
            return {"status": "success", "action": "list", "handshakes": handshakes}

        raise ValueError(f"Unsupported HandshakeTool action: {action!r}")
