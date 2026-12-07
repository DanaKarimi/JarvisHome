from typing import Any
from core.guardrails import SafetyLevel
from family.shared_board import SharedFamilyBoard
from memory.database import DatabaseManager
from tools.base import BaseTool


class FamilyBoardTool(BaseTool):
    """
    GREEN tool auto-discovered by ToolRegistry:
    Allows any family member's agent to add, list, or complete items on the SharedFamilyBoard.
    """

    name = "family_board_tool"
    description = "Add, list, or complete shared household items (events, shopping, announcements, presence)."
    safety_level = SafetyLevel.GREEN

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.board = SharedFamilyBoard(db_manager=db_manager)

    def execute(self, user_id: int, action: str = "list", **kwargs: Any) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "add":
            item_type = kwargs.get("item_type", "announcement")
            title = kwargs.get("title")
            if not title:
                raise ValueError("'title' is required for family_board_tool action='add'")
            item = self.board.add_item(
                user_id=user_id,
                item_type=str(item_type),
                title=str(title),
                details=kwargs.get("details"),
                event_at=kwargs.get("event_at"),
            )
            return {"status": "success", "action": "add", "item": item}

        if act == "list":
            items = self.board.list_items(
                item_type=kwargs.get("item_type"),
                status=kwargs.get("status", "active"),
            )
            return {"status": "success", "action": "list", "items": items}

        if act in {"complete", "cancel", "update_status"}:
            item_id = kwargs.get("item_id")
            if item_id is None:
                raise ValueError("'item_id' is required to update a SharedFamilyBoard item")
            new_status = "completed" if act == "complete" else (
                "cancelled" if act == "cancel" else str(kwargs.get("status", "completed"))
            )
            updated = self.board.update_status(
                user_id=user_id,
                item_id=int(item_id),
                status=new_status,
            )
            return {"status": "success", "action": act, "item": updated}

        raise ValueError(f"Unsupported FamilyBoardTool action: {action!r}")
