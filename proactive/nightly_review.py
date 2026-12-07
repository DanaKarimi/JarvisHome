from datetime import datetime, timezone
from typing import Any
from brain.router import BrainRouter
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from memory.memory_manager import MemoryManager


class NightlyReviewer:
    """
    Nightly Review & Smart Forgetting Engine:
    1. Reviews pending and overdue tasks for `user_id`.
    2. Smart Forgetting: Queries `semantic_memories` for `user_id` and prunes/deletes old,
       low-importance entries (`importance_score < 0.35` AND older than 14 days), while
       strictly preserving high-importance memories (`importance_score >= 0.35`) regardless of age.
    3. Synthesizes a next-day focus strategy into Layer 1 Working Memory (`todays_focus`)
       and records a `ThoughtTrace` summarizing the pruned count and planned priorities.
    4. When a `BrainRouter` is attached (such as in `run_daemon.py`), explicitly passes
       `task_type="nightly_review"` so the reflection runs on Local LLM (`Ollama`) with
       zero online API credits.
    """

    DEFAULT_IMPORTANCE_THRESHOLD = 0.35
    DEFAULT_OLDER_THAN_DAYS = 14

    def __init__(
        self,
        memory_manager: MemoryManager | None = None,
        trace_manager: ThoughtTraceManager | None = None,
        brain_router: BrainRouter | None = None,
    ):
        self.memory = memory_manager or MemoryManager()
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.memory.db)
        self.brain = brain_router

    def run_for_user(
        self,
        user_id: int,
        now: datetime | None = None,
        importance_threshold: float = DEFAULT_IMPORTANCE_THRESHOLD,
        older_than_days: int = DEFAULT_OLDER_THAN_DAYS,
        task_type: str = "nightly_review",
    ) -> dict[str, Any]:
        current_time = now or datetime.now(timezone.utc)
        tasks = self.memory.list_tasks(user_id=user_id)

        pending_tasks = [t for t in tasks if t["status"] != "completed"]
        overdue_tasks = [
            t
            for t in pending_tasks
            if t.get("due_at") is not None and t["due_at"] < current_time
        ]

        # Step 2: Smart Forgetting (prune low-importance memories older than 14 days)
        pruned_memories = self.memory.db.prune_low_importance_memories(
            user_id=user_id,
            max_importance_score=importance_threshold,
            older_than_days=older_than_days,
            now=current_time,
        )
        remaining_memories = self.memory.db.list_semantic_memories(user_id=user_id)

        # Step 3: Build next-day focus strategy and store in Layer 1 Working Memory
        if overdue_tasks:
            top_targets = ", ".join(t["title"] for t in overdue_tasks[:2])
            next_day_focus = (
                f"Resolve {len(overdue_tasks)} overdue task(s) first ({top_targets}), "
                f"then advance {len(pending_tasks) - len(overdue_tasks)} pending task(s)."
            )
        elif pending_tasks:
            top_targets = ", ".join(t["title"] for t in pending_tasks[:2])
            next_day_focus = f"Execute top pending priorities: {top_targets}."
        else:
            next_day_focus = "Inbox zero achieved — focus on deep strategic exploration."

        brain_summary: dict[str, Any] | None = None
        if self.brain is not None:
            brain_summary = self.brain.generate(
                user_id=user_id,
                prompt=(
                    f"Nightly review summary: {len(pending_tasks)} pending tasks, "
                    f"{len(overdue_tasks)} overdue tasks, {len(pruned_memories)} pruned memories, "
                    f"{len(remaining_memories)} preserved memories. Focus: {next_day_focus}"
                ),
                task_type=task_type,
            )

        updated_working_state = self.memory.set_working_state(
            user_id=user_id,
            active_context="Nightly cognitive consolidation completed",
            todays_focus=next_day_focus,
            recent_state={
                "last_nightly_review_at": current_time.isoformat(),
                "overdue_count": len(overdue_tasks),
                "pending_count": len(pending_tasks),
                "pruned_memories_count": len(pruned_memories),
                "local_llm_summary": brain_summary.get("response") if brain_summary else None,
            },
        )

        trace = self.traces.record_trace(
            user_id=user_id,
            trigger_type="nightly_review",
            inputs_considered={
                "pending_task_count": len(pending_tasks),
                "overdue_task_count": len(overdue_tasks),
                "overdue_titles": [t["title"] for t in overdue_tasks],
                "importance_threshold": importance_threshold,
                "older_than_days": older_than_days,
                "pruned_memory_ids": [m["id"] for m in pruned_memories],
                "preserved_memory_count": len(remaining_memories),
                "brain_provider": brain_summary.get("provider") if brain_summary else None,
                "brain_model": brain_summary.get("model") if brain_summary else None,
            },
            reasoning_steps=[
                f"Audited {len(pending_tasks)} non-completed task(s); identified {len(overdue_tasks)} overdue task(s).",
                (
                    f"Executed Smart Forgetting: pruned {len(pruned_memories)} memory entry/entries with "
                    f"importance_score < {importance_threshold} older than {older_than_days} days; "
                    f"preserved {len(remaining_memories)} memory entry/entries."
                ),
                f"Updated Layer 1 Working Memory todays_focus to: '{next_day_focus}'.",
            ],
            final_decision=(
                f"Pruned {len(pruned_memories)} low-value old memories, preserved {len(remaining_memories)} memories, "
                f"and set next-day focus: {next_day_focus}"
            ),
        )

        jarvis_logger.bind(
            user_id=user_id,
            overdue_count=len(overdue_tasks),
            pruned_count=len(pruned_memories),
            preserved_count=len(remaining_memories),
            trace_id=trace["id"],
        ).info("Completed Nightly Review & Smart Forgetting for user")

        return {
            "user_id": user_id,
            "pending_tasks": pending_tasks,
            "overdue_tasks": overdue_tasks,
            "pruned_memories": pruned_memories,
            "remaining_memories": remaining_memories,
            "todays_focus": next_day_focus,
            "working_state": updated_working_state,
            "brain_summary": brain_summary,
            "trace": trace,
        }
