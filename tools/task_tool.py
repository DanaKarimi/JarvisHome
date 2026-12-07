from datetime import datetime
from typing import Any
from core.guardrails import SafetyLevel
from memory.memory_manager import MemoryManager
from tools.base import BaseTool


class TaskTool(BaseTool):
    """
    GREEN tool: Add, list, and complete user tasks via MemoryManager.
    """

    name = "task_tool"
    description = "Add, list, and complete user tasks strictly scoped to user_id."
    safety_level = SafetyLevel.GREEN

    def __init__(self, memory_manager: MemoryManager | None = None):
        self.memory = memory_manager or MemoryManager()

    def execute(self, user_id: int, action: str = "list", **kwargs: Any) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "add":
            title = kwargs.get("title")
            if not title:
                raise ValueError("Task 'title' is required for action='add'")
            task = self.memory.add_task(
                user_id=user_id,
                title=title,
                description=kwargs.get("description", ""),
                status=kwargs.get("status", "pending"),
                due_at=kwargs.get("due_at"),
                priority=int(kwargs.get("priority", 3)),
            )
            return {"status": "success", "action": "add", "task": task}

        if act == "list":
            tasks = self.memory.list_tasks(user_id=user_id, status=kwargs.get("status"))
            return {"status": "success", "action": "list", "tasks": tasks}

        if act == "complete":
            task_id = kwargs.get("task_id")
            if task_id is None:
                raise ValueError("'task_id' is required for action='complete'")
            updated = self.memory.update_task_status(user_id=user_id, task_id=int(task_id), status="completed")
            return {"status": "success", "action": "complete", "task": updated}

        raise ValueError(f"Unsupported TaskTool action: {action!r}")
