from datetime import datetime, timedelta, timezone
import pytest
from core.thought_trace import ThoughtTraceManager
from memory.memory_manager import MemoryManager
from proactive.governor import AntiSpamGovernor
from proactive.heartbeat import CognitiveHeartbeat
from proactive.nightly_review import NightlyReviewer
from tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def memory_manager() -> MemoryManager:
    mm = MemoryManager()
    mm.initialize()
    with mm.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE username IN ('p3_user_a', 'p3_user_b');")
    return mm


@pytest.fixture(scope="module")
def test_users(memory_manager: MemoryManager) -> tuple[dict, dict]:
    user_a = memory_manager.create_user(
        username="p3_user_a",
        display_name="Commander Alice",
        persona={
            "tone": "tactical, crisp, data-driven",
            "style": "military briefing bullets",
            "motivation_rules": ["Prioritize critical path blockers first"],
        },
    )
    user_b = memory_manager.create_user(
        username="p3_user_b",
        display_name="Creative Bob",
        persona={
            "tone": "calm, mindful, encouraging",
            "style": "conversational coaching",
            "motivation_rules": ["Protect creative flow blocks"],
        },
    )
    return user_a, user_b


def test_a_self_wakeup_and_cognitive_heartbeat(
    memory_manager: MemoryManager, test_users: tuple[dict, dict]
):
    """
    a) Self-Wakeup & Heartbeat:
    Registering a wakeup via `wakeup_tool` persists it in PostgreSQL;
    running `heartbeat.run_tick()` at/after `trigger_at` marks it `triggered`,
    delivers a persona-aware message, and creates a `ThoughtTrace`.
    """
    user_a, _ = test_users
    registry = ToolRegistry(auto_discover=True)

    # Verify wakeup_tool is auto-discovered
    tool_names = {t["name"] for t in registry.list_tools()}
    assert "wakeup_tool" in tool_names

    now = datetime.now(timezone.utc)
    trigger_time = now - timedelta(minutes=1)  # Due 1 minute ago

    memory_manager.add_task(
        user_id=user_a["id"],
        title="Deploy Phase 3 Cognitive Engine",
        description="Verify heartbeat and nightly smart forgetting",
        due_at=now - timedelta(hours=2),  # Overdue task
        priority=1,
    )

    scheduled_res = registry.execute(
        "wakeup_tool",
        user_id=user_a["id"],
        action="set_self_wakeup",
        trigger_at=trigger_time.isoformat(),
        reason="Check deployment status of Phase 3 Cognitive Engine",
        context={"priority": "normal", "source": "test_phase3"},
    )
    assert scheduled_res["status"] == "success"
    wakeup_row = scheduled_res["wakeup"]
    assert wakeup_row["status"] == "scheduled"
    assert wakeup_row["user_id"] == user_a["id"]

    heartbeat = CognitiveHeartbeat(memory_manager=memory_manager)
    tick_results = heartbeat.run_tick(now=now, user_id=user_a["id"])

    assert len(tick_results) == 1
    item = tick_results[0]
    assert item["wakeup"]["id"] == wakeup_row["id"]
    assert item["wakeup"]["status"] == "triggered"

    # Persona-aware message check
    msg = item["message"]
    assert msg["status"] == "delivered"
    assert "Commander Alice" in msg["content"]
    assert "tactical, crisp, data-driven" in msg["content"]
    assert "Check deployment status of Phase 3 Cognitive Engine" in msg["content"]

    # ThoughtTrace created
    trace = item["trace"]
    assert trace["user_id"] == user_a["id"]
    assert trace["trigger_type"] == "self_wakeup_triggered"


def test_b_nightly_review_and_smart_forgetting(
    memory_manager: MemoryManager, test_users: tuple[dict, dict]
):
    """
    b) Nightly Review & Smart Forgetting:
    Seed overdue tasks, an old low-importance memory (20 days old, score 0.2),
    and an old high-importance memory (20 days old, score 0.9).
    Run NightlyReviewer; verify the low-importance memory is pruned,
    the high-importance memory remains intact, and `todays_focus` in Working Memory is updated.
    """
    user_a, _ = test_users
    now = datetime.now(timezone.utc)
    twenty_days_ago = now - timedelta(days=20)

    low_mem = memory_manager.add_semantic_memory(
        user_id=user_a["id"],
        content="Temporary coffee shop wifi password from 3 weeks ago",
        category="ephemeral_trivia",
        importance_score=0.20,
    )
    high_mem = memory_manager.add_semantic_memory(
        user_id=user_a["id"],
        content="Core architecture mandate: 100% strict user_id database and filesystem isolation",
        category="core_principle",
        importance_score=0.90,
    )

    # Backdate both memories to 20 days ago
    with memory_manager.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE semantic_memories SET created_at = %s WHERE id IN (%s, %s) AND user_id = %s;",
                (twenty_days_ago, low_mem["id"], high_mem["id"], user_a["id"]),
            )

    reviewer = NightlyReviewer(memory_manager=memory_manager)
    review_result = reviewer.run_for_user(user_id=user_a["id"], now=now)

    pruned_ids = {m["id"] for m in review_result["pruned_memories"]}
    remaining_ids = {m["id"] for m in review_result["remaining_memories"]}

    assert low_mem["id"] in pruned_ids, "Old low-importance memory (score 0.2) should have been pruned!"
    assert high_mem["id"] not in pruned_ids, "Old high-importance memory (score 0.9) must NEVER be pruned!"
    assert high_mem["id"] in remaining_ids

    # Verify Layer 1 Working Memory `todays_focus` was updated with overdue task strategy
    working_state = memory_manager.get_working_state(user_a["id"])
    assert working_state["todays_focus"] is not None
    assert "overdue" in working_state["todays_focus"].lower()
    assert "Deploy Phase 3 Cognitive Engine" in working_state["todays_focus"]
    assert review_result["trace"]["trigger_type"] == "nightly_review"


def test_c_morning_briefing_and_xray_trace_isolation(
    memory_manager: MemoryManager, test_users: tuple[dict, dict]
):
    """
    c) Morning Briefing & `/trace` Isolation:
    Simulate a `morning_wakeup` event; call `format_trace_command(user_a)` to confirm
    it clearly explains the trigger and factors, and verify `user_b` cannot see `user_a`'s traces.
    """
    user_a, user_b = test_users
    heartbeat = CognitiveHeartbeat(memory_manager=memory_manager)
    traces = ThoughtTraceManager(db_manager=memory_manager.db)

    event_res = heartbeat.handle_event(
        user_id=user_a["id"],
        event_type="morning_wakeup",
        metadata={"sleep_score": 92, "note": "Ready for high-output deep work block"},
    )
    assert event_res["event_type"] == "morning_wakeup"
    assert event_res["message"]["status"] == "delivered"

    formatted_a = traces.format_trace_command(user_id=user_a["id"], limit=2)
    assert "[X-Ray Mind /trace" in formatted_a
    assert "event:morning_wakeup" in formatted_a
    assert "Ready for high-output deep work block" in formatted_a
    assert "tactical, crisp, data-driven" in formatted_a

    # Strict user_id isolation: user_b has zero traces and cannot see user_a's traces
    traces_b = traces.get_recent_traces(user_id=user_b["id"], limit=10)
    assert traces_b == []
    formatted_b = traces.format_trace_command(user_id=user_b["id"], limit=5)
    assert "No thought traces found" in formatted_b
    assert "Commander Alice" not in formatted_b


def test_d_anti_spam_governor_dnd_and_rate_limit_queueing(
    memory_manager: MemoryManager, test_users: tuple[dict, dict]
):
    """
    d) Anti-Spam Governor & DND Queueing:
    - Enable DND for `user_a`, trigger a `normal` proactive message -> verify it is `queued` (not delivered).
    - Disable DND and call `flush_queued_messages` -> verify it transitions to `delivered`.
    - Also verify hourly rate-limit queueing when `max_proactive_per_hour` is exceeded.
    """
    user_a, _ = test_users
    governor = AntiSpamGovernor(db_manager=memory_manager.db)
    now = datetime.now(timezone.utc)

    # 1. Enable DND for user_a
    prefs = governor.set_dnd(user_id=user_a["id"], enabled=True, max_proactive_per_hour=5)
    assert prefs["dnd_enabled"] is True

    queued_msg = governor.evaluate_and_send(
        user_id=user_a["id"],
        content="Normal proactive check-in while DND is ON",
        priority="normal",
        now=now,
    )
    assert queued_msg["status"] == "queued"
    assert queued_msg["delivered_at"] is None

    # Verify it is stored in PostgreSQL as queued
    queued_in_db = memory_manager.db.get_proactive_messages(user_id=user_a["id"], status="queued")
    assert any(m["id"] == queued_msg["id"] for m in queued_in_db)

    # 2. Disable DND and flush queued messages -> transitions to delivered
    governor.set_dnd(user_id=user_a["id"], enabled=False, max_proactive_per_hour=3)
    flushed = governor.flush_queued_messages(user_id=user_a["id"], now=now + timedelta(minutes=5))
    assert len(flushed) >= 1
    assert any(m["id"] == queued_msg["id"] and m["status"] == "delivered" for m in flushed)

    # 3. Verify Hourly Rate-Limit Queueing (user_a already has >= 3 delivered messages in the last hour)
    rate_limited_msg = governor.evaluate_and_send(
        user_id=user_a["id"],
        content="Proactive message exceeding hourly rate cap of 3/hr",
        priority="normal",
        now=now + timedelta(minutes=6),
    )
    assert rate_limited_msg["status"] == "queued"

    # Urgent message bypasses rate limit even when cap is reached
    urgent_msg = governor.evaluate_and_send(
        user_id=user_a["id"],
        content="URGENT: Production database disk usage at 98%",
        priority="urgent",
        now=now + timedelta(minutes=7),
    )
    assert urgent_msg["status"] == "delivered"
