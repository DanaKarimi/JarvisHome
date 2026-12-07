from datetime import datetime, timezone
from typing import Any
from core.guardrails import SafetyLevel
from memory.database import DatabaseManager
from tools.base import BaseTool


def set_self_wakeup(
    user_id: int,
    trigger_at: datetime | str,
    reason: str,
    context: dict[str, Any] | None = None,
    db_manager: DatabaseManager | None = None,
) -> dict[str, Any]:
    """
    Schedules a future self-wakeup persisted in PostgreSQL `wakeups` strictly scoped to `user_id`.
    """
    db = db_manager or DatabaseManager()
    if isinstance(trigger_at, str):
        parsed_dt = datetime.fromisoformat(trigger_at)
    elif isinstance(trigger_at, datetime):
        parsed_dt = trigger_at
    else:
        raise TypeError(f"trigger_at must be datetime or ISO-8601 string, got {type(trigger_at)!r}")

    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)

    return db.schedule_wakeup(
        user_id=user_id,
        trigger_at=parsed_dt,
        reason=reason,
        context=context or {},
    )


class WakeupTool(BaseTool):
    """
    GREEN tool auto-discovered by ToolRegistry:
    Allows Jarvis to schedule or list future self-wakeups in PostgreSQL `wakeups`.
    """

    name = "wakeup_tool"
    description = "Schedule or list autonomous self-wakeups for a user in PostgreSQL."
    safety_level = SafetyLevel.GREEN

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.db = db_manager or DatabaseManager()

    def execute(self, user_id: int, action: str = "set", **kwargs: Any) -> dict[str, Any]:
        act = action.strip().lower()
        if act in {"set", "schedule", "set_self_wakeup"}:
            trigger_at = kwargs.get("trigger_at")
            reason = kwargs.get("reason")
            if not trigger_at or not reason:
                raise ValueError("'trigger_at' and 'reason' are required to schedule a self-wakeup")
            wakeup = set_self_wakeup(
                user_id=user_id,
                trigger_at=trigger_at,
                reason=str(reason),
                context=kwargs.get("context"),
                db_manager=self.db,
            )
            return {"status": "success", "action": "set_self_wakeup", "wakeup": wakeup}

        if act == "list":
            wakeups = self.db.get_wakeups(user_id=user_id, status=kwargs.get("status"))
            return {"status": "success", "action": "list", "wakeups": wakeups}

        raise ValueError(f"Unsupported WakeupTool action: {action!r}")
