from datetime import datetime, timedelta, timezone
from typing import Any
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from memory.database import DatabaseManager


class AntiSpamGovernor:
    """
    Evaluates every outgoing proactive message before delivery:
    - Checks if `dnd_enabled` is True or `now < dnd_until`.
    - Checks hourly rate limit (`max_proactive_per_hour` delivered messages in the last 60 minutes).
    - If DND is active or rate limit is exceeded and `priority != "urgent"`, defers delivery by
      persisting in `proactive_messages` with `status="queued"` and logging a ThoughtTrace.
    - Provides `flush_queued_messages(user_id)` to deliver queued messages once DND is disabled.
    """

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        trace_manager: ThoughtTraceManager | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.db)

    def set_dnd(
        self,
        user_id: int,
        enabled: bool,
        dnd_until: datetime | None = None,
        max_proactive_per_hour: int | None = None,
    ) -> dict[str, Any]:
        return self.db.upsert_user_preferences(
            user_id=user_id,
            dnd_enabled=enabled,
            dnd_until=dnd_until,
            clear_dnd_until=(not enabled and dnd_until is None),
            max_proactive_per_hour=max_proactive_per_hour,
        )

    def evaluate_and_send(
        self,
        user_id: int,
        content: str,
        priority: str = "normal",
        trace_id: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current_time = now or datetime.now(timezone.utc)
        prefs = self.db.get_user_preferences(user_id=user_id)
        prio = priority.strip().lower()

        dnd_active = bool(prefs["dnd_enabled"])
        dnd_until = prefs.get("dnd_until")
        if dnd_until is not None and current_time < dnd_until:
            dnd_active = True

        one_hour_ago = current_time - timedelta(hours=1)
        delivered_last_hour = self.db.count_recent_delivered_proactive_messages(
            user_id=user_id,
            since=one_hour_ago,
        )
        max_per_hour = int(prefs["max_proactive_per_hour"])
        rate_limited = delivered_last_hour >= max_per_hour

        if prio != "urgent" and (dnd_active or rate_limited):
            defer_reasons: list[str] = []
            if dnd_active:
                defer_reasons.append("DND/Focus mode is active")
            if rate_limited:
                defer_reasons.append(
                    f"Hourly rate limit reached ({delivered_last_hour}/{max_per_hour} in last 60m)"
                )
            reason_str = "; ".join(defer_reasons)

            gov_trace = self.traces.record_trace(
                user_id=user_id,
                trigger_type="anti_spam_governor_defer",
                inputs_considered={
                    "dnd_enabled": prefs["dnd_enabled"],
                    "dnd_until": str(dnd_until) if dnd_until else None,
                    "delivered_last_hour": delivered_last_hour,
                    "max_proactive_per_hour": max_per_hour,
                    "priority": prio,
                },
                reasoning_steps=[
                    f"Evaluated outgoing proactive message (priority='{prio}').",
                    f"Detected delivery block: {reason_str}.",
                    "Message is not marked 'urgent'; queuing instead of interrupting the user.",
                ],
                final_decision=f"Queued message in proactive_messages ({reason_str}).",
            )
            effective_trace_id = trace_id or gov_trace["id"]
            msg = self.db.create_proactive_message(
                user_id=user_id,
                content=content,
                priority=prio,
                status="queued",
                trace_id=effective_trace_id,
                delivered_at=None,
            )
            jarvis_logger.bind(
                user_id=user_id,
                message_id=msg["id"],
                reason=reason_str,
            ).info("AntiSpamGovernor queued proactive message")
            return msg

        msg = self.db.create_proactive_message(
            user_id=user_id,
            content=content,
            priority=prio,
            status="delivered",
            trace_id=trace_id,
            delivered_at=current_time,
        )
        jarvis_logger.bind(
            user_id=user_id,
            message_id=msg["id"],
            priority=prio,
        ).info("AntiSpamGovernor delivered proactive message immediately")
        return msg

    def flush_queued_messages(
        self,
        user_id: int,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """
        Delivers queued messages for `user_id` once DND is disabled.
        If DND is still active, returns an empty list without delivering.
        """
        current_time = now or datetime.now(timezone.utc)
        prefs = self.db.get_user_preferences(user_id=user_id)
        dnd_active = bool(prefs["dnd_enabled"]) or (
            prefs.get("dnd_until") is not None and current_time < prefs["dnd_until"]
        )
        if dnd_active:
            jarvis_logger.bind(user_id=user_id).debug(
                "flush_queued_messages skipped because DND is still active"
            )
            return []

        flushed = self.db.mark_queued_messages_delivered(user_id=user_id, delivered_at=current_time)
        if flushed:
            self.traces.record_trace(
                user_id=user_id,
                trigger_type="anti_spam_governor_flush",
                inputs_considered={"flushed_count": len(flushed), "dnd_enabled": False},
                reasoning_steps=[
                    "Confirmed DND/Focus mode is now disabled.",
                    f"Flushed {len(flushed)} queued proactive message(s) to delivered state.",
                ],
                final_decision=f"Delivered {len(flushed)} previously queued message(s).",
            )
            jarvis_logger.bind(user_id=user_id, flushed_count=len(flushed)).info(
                "Flushed queued proactive messages after DND deactivation"
            )
        return flushed
