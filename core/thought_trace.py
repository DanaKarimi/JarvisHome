import json
from typing import Any
from core.logger import jarvis_logger
from memory.database import DatabaseManager


class ThoughtTraceManager:
    """
    X-Ray Mind (`Thought Trace` / `/trace`):
    Records structured decision traces in `thought_traces` whenever Jarvis makes a proactive
    decision, triggers a wakeup, defers a message via the governor, or runs a nightly review.
    Strictly enforces `user_id` isolation so User B can NEVER view User A's traces.
    """

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.db = db_manager or DatabaseManager()

    def record_trace(
        self,
        user_id: int,
        trigger_type: str,
        inputs_considered: dict[str, Any],
        reasoning_steps: list[str] | dict[str, Any] | str,
        final_decision: str,
    ) -> dict[str, Any]:
        return self.db.create_thought_trace(
            user_id=user_id,
            trigger_type=trigger_type,
            inputs_considered=inputs_considered,
            reasoning_steps=reasoning_steps,
            final_decision=final_decision,
        )

    def get_recent_traces(self, user_id: int, limit: int = 1) -> list[dict[str, Any]]:
        return self.db.get_thought_traces(user_id=user_id, limit=limit)

    def format_trace_command(self, user_id: int, limit: int = 1) -> str:
        """
        Backs the `/trace` command: returns a clean, human-readable breakdown of why
        the agent took its latest action(s) strictly for `user_id`.
        """
        traces = self.get_recent_traces(user_id=user_id, limit=limit)
        if not traces:
            return f"[X-Ray Mind /trace] No thought traces found for user_id={user_id}."

        blocks: list[str] = []
        for t in traces:
            inputs_str = json.dumps(t["inputs_considered"], indent=2, default=str)
            steps = t["reasoning_steps"]
            if isinstance(steps, list):
                steps_str = "\n".join(f"  {idx}. {step}" for idx, step in enumerate(steps, start=1))
            else:
                steps_str = f"  - {steps}"

            block = (
                f"=== [X-Ray Mind /trace #{t['id']}] ===\n"
                f"User ID         : {t['user_id']}\n"
                f"Timestamp       : {t['created_at']}\n"
                f"Trigger         : {t['trigger_type']}\n"
                f"Inputs/Factors  : {inputs_str}\n"
                f"Reasoning Steps :\n{steps_str}\n"
                f"Final Decision  : {t['final_decision']}"
            )
            blocks.append(block)

        jarvis_logger.bind(user_id=user_id, trace_count=len(traces)).debug("Formatted /trace output")
        return "\n\n".join(blocks)
