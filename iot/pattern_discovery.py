"""Data-driven Autonomous Pattern Discovery Engine (uses Local Ollama at zero online API cost)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from brain.router import BrainRouter
from config.settings import settings
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from memory.database import DatabaseManager


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _canonical_action_state(state_json: dict[str, Any]) -> dict[str, Any]:
    if "power" in state_json:
        return {"power": str(state_json["power"]).lower()}
    return {k: v for k, v in sorted(state_json.items()) if k != "dps"}


class PatternDiscoveryEngine:
    """
    Mines recurring household co-occurrences and time-bucket habits from `device_state_logs`
    and `household_events` with zero hardcoded automation scenarios.
    - Summarizes candidate patterns via `BrainRouter(..., task_type='routine_classification')`
      so summarization runs on Local Ollama (`LOCAL_MODEL`) with zero online API token cost.
    - Never proposes automated control actions for `observe_only` devices.
    """

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        brain_router: BrainRouter | None = None,
        trace_manager: ThoughtTraceManager | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.brain = brain_router
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.db)

    def _summarize_with_local_llm(
        self,
        default_title: str,
        default_desc: str,
        evidence_payload: dict[str, Any],
    ) -> tuple[str, str]:
        if self.brain is None:
            return default_title, default_desc

        prompt = (
            "Summarize this discovered household automation habit into a concise JSON object "
            'with keys "title" and "description". Keep it factual and short.\n'
            f"Evidence: {json.dumps(evidence_payload, default=str)}"
        )
        try:
            users = self.db.list_users()
            uid = int(users[0]["id"]) if users else 1
            out = self.brain.generate(
                user_id=uid,
                prompt=prompt,
                task_type="routine_classification",
            )
            raw_text = str(out.get("response") or "").strip()
            if raw_text.startswith("{") and raw_text.endswith("}"):
                parsed = json.loads(raw_text)
                title = str(parsed.get("title") or default_title).strip()[:240]
                desc = str(parsed.get("description") or default_desc).strip()
                if title and desc:
                    return title, desc
        except Exception as exc:
            jarvis_logger.bind(error=str(exc)).debug(
                "Falling back to deterministic routine summary after local LLM call"
            )
        return default_title, default_desc

    def discover_patterns(
        self,
        lookback_days: int = 30,
        min_evidence: int | None = None,
        min_confidence: float | None = None,
        cooccurrence_window_minutes: int = 15,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """
        Analyze historical `device_state_logs` and `household_events`, extract recurring
        co-occurrence and time-window habits, summarize via Local LLM, and persist
        qualifying patterns into `learned_routines` (`status='proposed'`).
        """
        current_time = _ensure_utc(now or datetime.now(timezone.utc))
        since = current_time - timedelta(days=lookback_days)
        req_evidence = int(min_evidence if min_evidence is not None else settings.PATTERN_MIN_EVIDENCE)
        req_confidence = float(min_confidence if min_confidence is not None else settings.PATTERN_MIN_CONFIDENCE)

        devices = {d["device_key"]: d for d in self.db.list_iot_devices(include_connection_config=False)}
        raw_logs = self.db.list_device_state_logs(limit=500, since=since)
        raw_events = self.db.list_household_events(limit=500, since=since)

        logs = sorted(raw_logs, key=lambda r: _ensure_utc(r["created_at"]))
        events = sorted(raw_events, key=lambda r: _ensure_utc(r["created_at"]))

        # Build unified trigger timeline from household_events and device state transitions
        triggers: list[dict[str, Any]] = []
        trigger_totals: dict[str, int] = defaultdict(int)

        for ev in events:
            tkey = f"event:{ev['event_type']}"
            trigger_totals[tkey] += 1
            triggers.append(
                {
                    "trigger_key": tkey,
                    "ts": _ensure_utc(ev["created_at"]),
                    "condition": {
                        "kind": "household_event",
                        "event_type": ev["event_type"],
                        "source_app": ev["source_app"],
                    },
                    "exclude_device_key": None,
                    "label": f"{ev['source_app']} ({ev['event_type']})",
                }
            )

        for log in logs:
            canon = _canonical_action_state(log.get("new_state_json") or {})
            if not canon:
                continue
            state_tag = json.dumps(canon, sort_keys=True)
            tkey = f"dev:{log['device_key']}:{state_tag}"
            trigger_totals[tkey] += 1
            triggers.append(
                {
                    "trigger_key": tkey,
                    "ts": _ensure_utc(log["created_at"]),
                    "condition": {
                        "kind": "device_state",
                        "device_key": log["device_key"],
                        "category": log["category"],
                        "state": canon,
                    },
                    "exclude_device_key": log["device_key"],
                    "label": f"{log['device_key']} -> {canon}",
                }
            )

        # 1. Sequence Co-Occurrences: trigger followed within N minutes by autonomous target transition
        window_td = timedelta(minutes=cooccurrence_window_minutes)
        seq_counts: dict[tuple[str, str, str], dict[str, Any]] = {}

        for trig in triggers:
            trig_ts = trig["ts"]
            tkey = trig["trigger_key"]
            seen_targets_this_trig: set[str] = set()

            for log in logs:
                target_key = log["device_key"]
                if target_key == trig["exclude_device_key"]:
                    continue
                target_dev = devices.get(target_key)
                if not target_dev or target_dev.get("autonomy_mode") == "observe_only":
                    continue
                log_ts = _ensure_utc(log["created_at"])
                if log_ts < trig_ts or log_ts > (trig_ts + window_td):
                    continue
                if target_key in seen_targets_this_trig:
                    continue

                action_state = _canonical_action_state(log.get("new_state_json") or {})
                if not action_state:
                    continue
                seen_targets_this_trig.add(target_key)
                action_tag = json.dumps(action_state, sort_keys=True)
                bucket_key = (tkey, target_key, action_tag)
                if bucket_key not in seq_counts:
                    seq_counts[bucket_key] = {
                        "trigger_condition": {
                            **trig["condition"],
                            "within_minutes": cooccurrence_window_minutes,
                        },
                        "trigger_label": trig["label"],
                        "target_device": target_dev,
                        "action_state": action_state,
                        "count": 0,
                        "hours": [],
                    }
                seq_counts[bucket_key]["count"] += 1
                seq_counts[bucket_key]["hours"].append(log_ts.hour)

        candidates: list[dict[str, Any]] = []
        for (tkey, target_key, action_tag), info in seq_counts.items():
            cnt = int(info["count"])
            total_trig = max(1, int(trigger_totals[tkey]))
            confidence = round(min(1.0, cnt / total_trig), 3)
            if cnt < req_evidence or confidence < req_confidence:
                continue

            target_dev = info["target_device"]
            action_state = info["action_state"]
            pattern_key = f"seq:{tkey}->{target_key}:{action_tag}"
            default_title = (
                f"Auto-adjust {target_dev['name']} after {info['trigger_label']}"
            )
            default_desc = (
                f"Observed {cnt}/{total_trig} times within {cooccurrence_window_minutes}m: "
                f"{info['trigger_label']} followed by {target_key} setting {action_state}."
            )
            title, desc = self._summarize_with_local_llm(
                default_title=default_title,
                default_desc=default_desc,
                evidence_payload={
                    "pattern_key": pattern_key,
                    "trigger": info["trigger_condition"],
                    "target_device": target_key,
                    "action": action_state,
                    "evidence_count": cnt,
                    "confidence": confidence,
                },
            )
            saved = self.db.upsert_learned_routine(
                pattern_key=pattern_key,
                title=title,
                description=desc,
                trigger_condition_json=info["trigger_condition"],
                suggested_action_json={
                    "device_key": target_key,
                    "room": target_dev.get("room"),
                    "desired_state": action_state,
                },
                confidence=confidence,
                evidence_count=cnt,
            )
            candidates.append(saved)

        # 2. Time-Bucket Habits (2-hour windows per autonomous device + state)
        tv_logs = [
            (_ensure_utc(lg["created_at"]), _canonical_action_state(lg.get("new_state_json") or {}))
            for lg in logs
            if lg.get("category") == "tv"
        ]
        device_state_totals: dict[tuple[str, str], int] = defaultdict(int)
        habit_buckets: dict[tuple[str, int, str], dict[str, Any]] = {}

        for log in logs:
            target_key = log["device_key"]
            target_dev = devices.get(target_key)
            if not target_dev or target_dev.get("autonomy_mode") == "observe_only":
                continue
            action_state = _canonical_action_state(log.get("new_state_json") or {})
            if not action_state:
                continue
            action_tag = json.dumps(action_state, sort_keys=True)
            device_state_totals[(target_key, action_tag)] += 1

            log_ts = _ensure_utc(log["created_at"])
            bucket_start = (log_ts.hour // 2) * 2
            hkey = (target_key, bucket_start, action_tag)
            if hkey not in habit_buckets:
                habit_buckets[hkey] = {
                    "target_device": target_dev,
                    "action_state": action_state,
                    "count": 0,
                    "tv_on_during_count": 0,
                }
            habit_buckets[hkey]["count"] += 1

            # Track if a TV was recently active on within +-30m for contextual exception metadata
            for tv_ts, tv_state in tv_logs:
                if abs((log_ts - tv_ts).total_seconds()) <= 1800 and tv_state.get("power") == "on":
                    habit_buckets[hkey]["tv_on_during_count"] += 1
                    break

        for (target_key, bucket_start, action_tag), info in habit_buckets.items():
            cnt = int(info["count"])
            total_for_state = max(1, int(device_state_totals[(target_key, action_tag)]))
            confidence = round(min(1.0, cnt / total_for_state), 3)
            if cnt < req_evidence or confidence < req_confidence:
                continue

            target_dev = info["target_device"]
            action_state = info["action_state"]
            bucket_end = (bucket_start + 2) % 24
            pattern_key = f"habit:{target_key}:{bucket_start:02d}_{bucket_end:02d}:{action_tag}"
            trigger_cond = {
                "kind": "time_window",
                "hour_start_utc": bucket_start,
                "hour_end_utc": bucket_end,
                "tv_active_during_episodes": info["tv_on_during_count"],
            }
            default_title = (
                f"Routine {target_dev['name']} ({bucket_start:02d}:00-{bucket_end:02d}:00 UTC)"
            )
            default_desc = (
                f"Observed {cnt}/{total_for_state} times between {bucket_start:02d}:00 and "
                f"{bucket_end:02d}:00 UTC: {target_key} sets {action_state}."
            )
            title, desc = self._summarize_with_local_llm(
                default_title=default_title,
                default_desc=default_desc,
                evidence_payload={
                    "pattern_key": pattern_key,
                    "trigger": trigger_cond,
                    "target_device": target_key,
                    "action": action_state,
                    "evidence_count": cnt,
                    "confidence": confidence,
                },
            )
            saved = self.db.upsert_learned_routine(
                pattern_key=pattern_key,
                title=title,
                description=desc,
                trigger_condition_json=trigger_cond,
                suggested_action_json={
                    "device_key": target_key,
                    "room": target_dev.get("room"),
                    "desired_state": action_state,
                },
                confidence=confidence,
                evidence_count=cnt,
            )
            candidates.append(saved)

        jarvis_logger.bind(
            discovered_count=len(candidates),
            logs_analyzed=len(logs),
            events_analyzed=len(events),
        ).info("Completed PatternDiscoveryEngine scan")

        users = self.db.list_users()
        if users and candidates:
            admin_candidates = [u for u in users if u.get("role") == "admin"]
            trace_uid = int((admin_candidates[0] if admin_candidates else users[0])["id"])
            self.traces.record_trace(
                user_id=trace_uid,
                trigger_type="pattern_discovery",
                inputs_considered={
                    "logs_analyzed": len(logs),
                    "events_analyzed": len(events),
                    "min_evidence": req_evidence,
                    "min_confidence": req_confidence,
                },
                reasoning_steps=[
                    f"Analyzed {len(logs)} device_state_logs and {len(events)} household_events.",
                    f"Filtered strictly to autonomous devices (skipping observe_only devices).",
                    f"Upserted {len(candidates)} routine candidate(s) via Local LLM classification.",
                ],
                final_decision=f"Proposed {len(candidates)} data-driven routine(s) in learned_routines.",
            )

        return candidates
