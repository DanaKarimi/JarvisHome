"""Context-Aware Household Anomaly Detector (data-driven baseline, zero hardcoded curfews)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from memory.database import DatabaseManager


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class HouseholdAnomalyDetector:
    """
    Evaluates incoming `household_events` (such as smart lock unlocks) against the
    empirical 24-hour activity distribution learned from historical events and active
    household media/device context. Flags unusual off-pattern events as subtle admin alerts.
    """

    MONITORED_EVENT_TYPES = {"smart_lock", "security_sensor"}

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        sio: Any = None,
        trace_manager: ThoughtTraceManager | None = None,
        min_history: int = 5,
        anomaly_ratio_threshold: float = 0.05,
    ):
        self.db = db_manager or DatabaseManager()
        self.sio = sio
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.db)
        self.min_history = int(min_history)
        self.anomaly_ratio_threshold = float(anomaly_ratio_threshold)

    def _has_active_occupancy_context(self, event_dt: datetime) -> bool:
        """
        Check whether any active TV/media state or recent user-triggered device transition
        indicates household members are awake/present at `event_dt`.
        """
        devices = self.db.list_iot_devices(include_connection_config=False)
        for dev in devices:
            if dev.get("category") == "tv" and dev.get("is_online"):
                st = dev.get("state_json") or {}
                if str(st.get("power", "")).lower() == "on":
                    return True

        window_start = event_dt - timedelta(minutes=30)
        recent_logs = self.db.list_device_state_logs(limit=50, since=window_start)
        for log in recent_logs:
            log_dt = _ensure_utc(log["created_at"])
            if window_start <= log_dt <= event_dt + timedelta(minutes=2):
                if log.get("trigger_source") == "user":
                    return True
        return False

    async def evaluate_event(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """
        Compare `event` against historical events of the same `event_type`.
        Returns an anomaly alert dict (and emits `household_anomaly` to room `admins`)
        if the event falls outside normal empirical activity hours without active context.
        """
        etype = str(event.get("event_type") or "").strip().lower()
        if etype not in self.MONITORED_EVENT_TYPES:
            return None

        raw_ts = event.get("created_at")
        if isinstance(raw_ts, str):
            event_dt = _ensure_utc(datetime.fromisoformat(raw_ts))
        elif isinstance(raw_ts, datetime):
            event_dt = _ensure_utc(raw_ts)
        else:
            event_dt = datetime.now(timezone.utc)

        hist_rows = self.db.list_household_events(limit=500, event_type=etype)
        prior = [r for r in hist_rows if r.get("id") != event.get("id")]
        if len(prior) < self.min_history:
            return None

        hour_counts = [0] * 24
        for row in prior:
            ts = _ensure_utc(row["created_at"])
            hour_counts[ts.hour] += 1

        h = event_dt.hour
        window_count = hour_counts[(h - 1) % 24] + hour_counts[h] + hour_counts[(h + 1) % 24]
        window_ratio = window_count / len(prior)

        if window_ratio >= self.anomaly_ratio_threshold:
            return None

        if self._has_active_occupancy_context(event_dt):
            jarvis_logger.bind(event_id=event.get("id"), hour=h).info(
                "Off-pattern event suppressed due to active household media/user occupancy context"
            )
            return None

        anomaly = {
            "event_id": event.get("id"),
            "event_type": etype,
            "source_app": event.get("source_app"),
            "title": event.get("title"),
            "body": event.get("body"),
            "hour_utc": h,
            "window_ratio": round(window_ratio, 4),
            "baseline_samples": len(prior),
            "severity": "warning",
            "message": (
                f"Off-pattern {etype} event at {event_dt.strftime('%H:%M UTC')}: "
                f"only {window_count}/{len(prior)} historical events occurred near this window "
                "and no active TV/user occupancy context was detected."
            ),
            "detected_at": event_dt.isoformat(),
        }

        jarvis_logger.bind(
            event_id=event.get("id"),
            event_type=etype,
            hour_utc=h,
            window_ratio=anomaly["window_ratio"],
        ).warning("HouseholdAnomalyDetector flagged off-pattern household event")

        users = self.db.list_users()
        admins = [u for u in users if u.get("role") == "admin"]
        if admins:
            self.traces.record_trace(
                user_id=int(admins[0]["id"]),
                trigger_type="household_anomaly_detected",
                inputs_considered={
                    "event_id": event.get("id"),
                    "event_type": etype,
                    "hour_utc": h,
                    "window_count": window_count,
                    "baseline_samples": len(prior),
                    "window_ratio": anomaly["window_ratio"],
                },
                reasoning_steps=[
                    f"Built 24h empirical activity histogram from {len(prior)} prior '{etype}' events.",
                    f"3h smoothed window share at hour {h:02d}:00 UTC is {anomaly['window_ratio']:.2%} (< {self.anomaly_ratio_threshold:.0%}).",
                    "Checked household TV and recent user-triggered IoT logs; found no active occupancy context.",
                ],
                final_decision=f"Flagged off-pattern {etype} anomaly and emitted 'household_anomaly' to admins.",
            )

        if self.sio is not None:
            await self.sio.emit("household_anomaly", anomaly, room="admins")

        return anomaly
