import re
from typing import Any
from core.logger import jarvis_logger
from memory.memory_manager import MemoryManager


class LocalFallbackEngine:
    """
    Local Fallback Tier: Automatically triggered if the cloud LLM API fails, times out,
    or internet is offline (ConnectionError/TimeoutError).
    Handles essential offline operations directly against MemoryManager without crashing.
    """

    def __init__(self, memory_manager: MemoryManager | None = None):
        self.memory = memory_manager or MemoryManager()

    def handle(self, user_id: int, prompt: str, reason: str = "offline") -> dict[str, Any]:
        text = prompt.strip()
        lower = text.lower()
        jarvis_logger.bind(user_id=user_id, fallback_reason=reason).warning(
            "Executing LocalFallbackEngine for user request"
        )

        # 1. Add task offline: e.g., "add task: Buy milk" or "create task Finish report"
        add_task_match = re.match(
            r"^(?:please\s+)?(?:add|create)\s+(?:a\s+)?task(?:\s*[:\-]\s*|\s+)(.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if add_task_match:
            title = add_task_match.group(1).strip()
            task = self.memory.add_task(user_id=user_id, title=title, description="Created via Local Fallback")
            return {
                "tier": "local_fallback",
                "offline": True,
                "operation": "add_task",
                "task": task,
                "response": f"[Offline Local Fallback] Created task #{task['id']}: {task['title']}",
            }

        # 2. List tasks offline: e.g., "list tasks", "show my tasks", "get tasks"
        if any(kw in lower for kw in ("list task", "show task", "my tasks", "get tasks", "tasks")):
            tasks = self.memory.list_tasks(user_id=user_id)
            titles = ", ".join(f"#{t['id']} {t['title']} ({t['status']})" for t in tasks) or "No tasks found."
            return {
                "tier": "local_fallback",
                "offline": True,
                "operation": "list_tasks",
                "tasks": tasks,
                "response": f"[Offline Local Fallback] Tasks ({len(tasks)}): {titles}",
            }

        # 3. Save note / memory offline: e.g., "save note: Server IP is 10.0.0.5" or "remember: ..."
        note_match = re.match(
            r"^(?:please\s+)?(?:save\s+note|remember|note)(?:\s*[:\-]\s*|\s+)(.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if note_match:
            content = note_match.group(1).strip()
            mem = self.memory.add_semantic_memory(
                user_id=user_id,
                content=content,
                category="offline_note",
                importance_score=0.7,
            )
            return {
                "tier": "local_fallback",
                "offline": True,
                "operation": "save_note",
                "memory": mem,
                "response": f"[Offline Local Fallback] Saved note #{mem['id']}: {content}",
            }

        # 4. Basic status check
        state = self.memory.get_working_state(user_id=user_id)
        tasks = self.memory.list_tasks(user_id=user_id)
        return {
            "tier": "local_fallback",
            "offline": True,
            "operation": "status_check",
            "working_state": state,
            "pending_task_count": len(tasks),
            "response": (
                f"[Offline Local Fallback] System operational offline. "
                f"Active focus: {state.get('todays_focus') or 'None'}. "
                f"Total tasks: {len(tasks)}."
            ),
        }
