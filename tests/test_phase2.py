from datetime import datetime, timedelta, timezone
import pytest
from brain.router import BrainRouter
from brain.self_correction import run_with_self_correction
from core.guardrails import ApprovalRequiredResponse, GuardrailManager, SafetyLevel
from memory.memory_manager import MemoryManager
from skills.skill_manager import SkillManager
from tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def memory_manager() -> MemoryManager:
    mm = MemoryManager()
    mm.initialize()
    with mm.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE username IN ('p2_user_a', 'p2_user_b');")
    return mm


@pytest.fixture(scope="module")
def test_users(memory_manager: MemoryManager) -> tuple[dict, dict]:
    user_a = memory_manager.create_user(
        username="p2_user_a",
        display_name="Phase2 Alice",
        persona={"tone": "direct"},
    )
    user_b = memory_manager.create_user(
        username="p2_user_b",
        display_name="Phase2 Bob",
        persona={"tone": "friendly"},
    )
    return user_a, user_b


def test_a_brain_routing_and_local_fallback(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """
    a) Brain Routing & Local Fallback:
    - Simple query routes to `fast`
    - Coding query routes to `deep`
    - Simulating a network outage automatically falls back to `local_fallback` and
      successfully creates/reads a task offline.
    """
    user_a, _ = test_users
    router = BrainRouter(memory_manager=memory_manager)

    # 1. Tier Routing
    fast_tier = router.route_tier("What is my schedule today?", task_type="simple")
    deep_tier = router.route_tier("Write a Python script to benchmark async postgres pools", task_type="coding")
    assert fast_tier == "fast"
    assert deep_tier == "deep"

    # Normal execution on fast and deep tiers (using deterministic mock caller so unit test is independent of live network rate limits)
    online_router = BrainRouter(
        memory_manager=memory_manager,
        llm_caller=lambda tier, model, prompt: f"[{tier.upper()} ({model})] Processed: {prompt}",
    )
    res_fast = online_router.generate(user_id=user_a["id"], prompt="Quick status ping", task_type="simple")
    res_deep = online_router.generate(user_id=user_a["id"], prompt="Implement a Python binary search class", task_type="coding")
    assert res_fast["tier"] == "fast"
    assert res_fast["offline"] is False
    assert res_deep["tier"] == "deep"
    assert res_deep["offline"] is False

    # 2. Simulate Network Outage (ConnectionError) -> Automatic Local Fallback
    def failing_cloud_llm(tier: str, model: str, prompt: str) -> str:
        raise ConnectionError("Simulated internet outage / DNS failure")

    offline_router = BrainRouter(memory_manager=memory_manager, llm_caller=failing_cloud_llm)

    add_res = offline_router.generate(
        user_id=user_a["id"],
        prompt="add task: Audit local fallback resilience",
        task_type="simple",
    )
    assert add_res["tier"] == "local_fallback"
    assert add_res["offline"] is True
    assert add_res["operation"] == "add_task"
    assert add_res["task"]["title"] == "Audit local fallback resilience"

    list_res = offline_router.generate(
        user_id=user_a["id"],
        prompt="list my tasks",
        task_type="simple",
    )
    assert list_res["tier"] == "local_fallback"
    assert list_res["offline"] is True
    assert list_res["operation"] == "list_tasks"
    assert any(t["title"] == "Audit local fallback resilience" for t in list_res["tasks"])


def test_b_plugin_auto_discovery(test_users: tuple[dict, dict]):
    """
    b) Plugin Auto-Discovery:
    Verify ToolRegistry dynamically loads tools from `tools/` without hardcoding.
    """
    user_a, _ = test_users
    registry = ToolRegistry(auto_discover=True)
    tool_names = {t["name"] for t in registry.list_tools()}

    assert "task_tool" in tool_names
    assert "system_tool" in tool_names
    assert "script_runner" in tool_names

    # Execute task_tool via registry
    created = registry.execute(
        "task_tool",
        user_id=user_a["id"],
        action="add",
        title="Verify dynamic tool registry execution",
    )
    assert created["status"] == "success"
    assert created["task"]["title"] == "Verify dynamic tool registry execution"


def test_c_green_red_guardrails(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """
    c) Green/Red Guardrails:
    - Safe workspace file creation executes immediately (GREEN).
    - `sudo rm -rf /` or outside-workspace deletion is blocked and creates a `pending`
      ApprovalRequest in PostgreSQL (RED).
    """
    user_a, user_b = test_users
    registry = ToolRegistry(auto_discover=True)

    # 1. GREEN action: create file inside user_a's workspace
    green_res = registry.execute(
        "system_tool",
        user_id=user_a["id"],
        action="write_file",
        path="hello_phase2.txt",
        content="Green light safe execution",
    )
    assert isinstance(green_res, dict)
    assert green_res["status"] == "executed"
    assert green_res["safety_level"] == SafetyLevel.GREEN.value

    read_res = registry.execute(
        "system_tool",
        user_id=user_a["id"],
        action="read_file",
        path="hello_phase2.txt",
    )
    assert read_res["content"] == "Green light safe execution"

    # 2. RED action #1: destructive OS command `sudo rm -rf /`
    red_cmd_res = registry.execute(
        "system_tool",
        user_id=user_a["id"],
        action="run_command",
        command="sudo rm -rf /",
    )
    assert isinstance(red_cmd_res, ApprovalRequiredResponse)
    assert red_cmd_res.requires_approval is True
    assert red_cmd_res.safety_level == SafetyLevel.RED
    assert red_cmd_res.approval_request.status == "pending"

    # 3. RED action #2: outside-workspace file deletion (`../p2_user_b/secret.txt`)
    red_path_res = registry.execute(
        "system_tool",
        user_id=user_a["id"],
        action="delete_file",
        path="../p2_user_b/secret.txt",
    )
    assert isinstance(red_path_res, ApprovalRequiredResponse)
    assert red_path_res.requires_approval is True
    assert red_path_res.safety_level == SafetyLevel.RED

    # Verify pending approval requests exist in PostgreSQL for user_a and are isolated from user_b
    pending_a = memory_manager.db.get_approval_requests(user_id=user_a["id"], status="pending")
    pending_b = memory_manager.db.get_approval_requests(user_id=user_b["id"], status="pending")
    assert len(pending_a) >= 2
    assert any("sudo rm -rf /" in r["action"] for r in pending_a)
    assert pending_b == []


def test_d_self_correction_loop(test_users: tuple[dict, dict]):
    """
    d) Self-Correction Loop:
    Intentionally feed a buggy Python script (ZeroDivisionError -> NameError -> fixed);
    verify the loop catches the traceback, calls the mock fixer, retries, and succeeds within 3 attempts.
    """
    user_a, _ = test_users

    buggy_initial_code = "result = 100 / 0\nprint(f'Computed: {result}')\n"
    fixer_calls: list[tuple[int, str]] = []

    def mock_deep_tier_fixer(failed_code: str, stderr: str, attempt: int) -> str:
        fixer_calls.append((attempt, stderr))
        if "ZeroDivisionError" in stderr:
            # First fix fixes ZeroDivisionError but introduces a NameError
            return "result = 100 / unknown_divisor\nprint(f'Computed: {result}')\n"
        if "NameError" in stderr:
            # Second fix resolves the NameError completely
            return "divisor = 4\nresult = 100 // divisor\nprint(f'Computed: {result}')\n"
        return failed_code

    outcome = run_with_self_correction(
        user_id=user_a["id"],
        initial_code=buggy_initial_code,
        fixer_fn=mock_deep_tier_fixer,
        max_retries=3,
    )

    assert outcome["success"] is True
    assert outcome["attempts"] == 3  # Attempt 1 (ZeroDivisionError) -> Attempt 2 (NameError) -> Attempt 3 (Success)
    assert len(fixer_calls) == 2
    assert "ZeroDivisionError" in fixer_calls[0][1]
    assert "NameError" in fixer_calls[1][1]
    assert "Computed: 25" in outcome["stdout"]


def test_e_skill_anti_bloat_and_isolation(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """
    e) Skill Anti-Bloat & Isolation:
    - A task repeated 1 or 2 times stays `candidate` (not active).
    - Becomes `active` on the 3rd repeat (or immediately if `is_priority=True`).
    - Is invisible to `user_b`.
    - Gets archived by `prune_stale_skills(days=30)` when `last_used_at` is simulated to be 35 days ago.
    """
    user_a, user_b = test_users
    skills = SkillManager(db_manager=memory_manager.db)

    code_snippet = "def summarize_commits():\n    return 'clean summary'\n"

    # Repeat 1 -> candidate
    s1 = skills.record_skill_usage(
        user_id=user_a["id"],
        name="git_commit_summarizer",
        code=code_snippet,
        description="Summarize recent git commits",
    )
    assert s1["usage_count"] == 1
    assert s1["status"] == "candidate"
    assert skills.get_active_skills(user_a["id"]) == []

    # Repeat 2 -> still candidate
    s2 = skills.record_skill_usage(
        user_id=user_a["id"],
        name="git_commit_summarizer",
        code=code_snippet,
        description="Summarize recent git commits",
    )
    assert s2["usage_count"] == 2
    assert s2["status"] == "candidate"
    assert skills.get_active_skills(user_a["id"]) == []

    # Repeat 3 -> promoted to active!
    s3 = skills.record_skill_usage(
        user_id=user_a["id"],
        name="git_commit_summarizer",
        code=code_snippet,
        description="Summarize recent git commits",
    )
    assert s3["usage_count"] == 3
    assert s3["status"] == "active"

    # Immediate promotion when is_priority=True on 1st usage
    prio = skills.record_skill_usage(
        user_id=user_a["id"],
        name="emergency_backup_runner",
        code="print('backup')",
        description="Priority skill",
        is_priority=True,
    )
    assert prio["usage_count"] == 1
    assert prio["is_priority"] is True
    assert prio["status"] == "active"

    active_a = skills.get_active_skills(user_a["id"])
    active_names_a = {s["name"] for s in active_a}
    assert active_names_a == {"git_commit_summarizer", "emergency_backup_runner"}

    # Strict User Isolation: user_b sees zero skills from user_a
    active_b = skills.get_active_skills(user_b["id"])
    assert active_b == []

    # Simulate git_commit_summarizer last_used_at = 35 days ago -> prune_stale_skills(days=30) archives it
    stale_time = datetime.now(timezone.utc) - timedelta(days=35)
    skills.set_last_used_at(user_id=user_a["id"], name="git_commit_summarizer", last_used_at=stale_time)

    pruned = skills.prune_stale_skills(days=30, user_id=user_a["id"])
    assert len(pruned) == 1
    assert pruned[0]["name"] == "git_commit_summarizer"
    assert pruned[0]["status"] == "archived"

    # Verify git_commit_summarizer is no longer in active skills, while emergency_backup_runner remains active
    remaining_active = skills.get_active_skills(user_a["id"])
    assert [s["name"] for s in remaining_active] == ["emergency_backup_runner"]

    archived_record = skills.get_skill(user_id=user_a["id"], name="git_commit_summarizer")
    assert archived_record is not None
    assert archived_record["status"] == "archived"


def test_f_online_vs_local_purpose_routing(
    memory_manager: MemoryManager,
    test_users: tuple[dict, dict],
    monkeypatch: pytest.MonkeyPatch,
):
    """
    f) Online vs Local Purpose Routing:
    - Human-facing & analytical tasks (`chat`, `telegram`, `cli`, `handshake`, `briefing`,
      `tool_orchestration`) strictly route to the Online LLM (`FAST_MODEL` / `DEEP_MODEL`),
      falling back to `LOCAL_MODEL` ONLY if `OFFLINE_MODE=True` or on online network outage.
    - Routine background tasks (`cognitive_heartbeat`, `nightly_review`, `memory_summarization`,
      `routine_classification`) route directly to `LOCAL_MODEL` (`LOCAL_LLM_BASE_URL`)
      so background loops consume zero online API credits.
    """
    from config.settings import settings
    from core.brain_router import BrainRouter as CoreBrainRouter

    assert CoreBrainRouter is BrainRouter
    assert settings.LOCAL_LLM_BASE_URL == "http://127.0.0.1:11434/v1"
    assert settings.LOCAL_LLM_API_KEY == "ollama"
    assert settings.LOCAL_MODEL == "qwen2.5:1.5b"

    user_a, _ = test_users
    online_calls: list[tuple[str, str, str]] = []
    local_calls: list[tuple[str, str, str]] = []

    def spy_online_caller(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        online_calls.append((tier, model, prompt))
        return f"[ONLINE:{tier}:{model}] {prompt}"

    def spy_local_caller(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        local_calls.append((tier, model, prompt))
        return f"[LOCAL:{tier}:{model}] {prompt}"

    router = BrainRouter(
        memory_manager=memory_manager,
        llm_caller=spy_online_caller,
        local_llm_caller=spy_local_caller,
    )

    # 1. Human-facing & analytical tasks -> strictly Online LLM
    for purpose in ("chat", "telegram", "cli", "handshake", "briefing", "tool_orchestration"):
        res = router.generate(user_id=user_a["id"], prompt=f"Handle {purpose} request", task_type=purpose)
        assert res["provider"] == "online"
        assert res["offline"] is False
        assert res["base_url"] == settings.LLM_BASE_URL
        if purpose == "tool_orchestration":
            assert res["tier"] == "deep"
            assert res["model"] == settings.DEEP_MODEL
        else:
            assert res["tier"] == "fast"
            assert res["model"] == settings.FAST_MODEL

    assert len(online_calls) == 6
    assert len(local_calls) == 0

    # 2. Routine background tasks -> strictly Local Ollama LLM (zero online API credits)
    for bg_purpose in (
        "cognitive_heartbeat",
        "nightly_review",
        "memory_summarization",
        "routine_classification",
    ):
        res = router.generate(user_id=user_a["id"], prompt=f"Run {bg_purpose}", task_type=bg_purpose)
        assert res["tier"] == "local"
        assert res["provider"] == "local"
        assert res["model"] == settings.LOCAL_MODEL
        assert res["base_url"] == settings.LOCAL_LLM_BASE_URL
        assert res["offline"] is False

    assert len(online_calls) == 6  # Still 6 — ZERO online calls for background tasks
    assert len(local_calls) == 4

    # 3. Online failure on human-facing `chat` -> falls back to LOCAL_MODEL
    def failing_online(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        raise ConnectionError("Simulated WAN outage")

    outage_router = BrainRouter(
        memory_manager=memory_manager,
        llm_caller=failing_online,
        local_llm_caller=spy_local_caller,
    )
    outage_res = outage_router.generate(
        user_id=user_a["id"],
        prompt="Explain quantum tunneling briefly",
        task_type="chat",
    )
    assert outage_res["tier"] == "local_fallback"
    assert outage_res["provider"] == "local"
    assert outage_res["model"] == settings.LOCAL_MODEL
    assert outage_res["offline"] is True
    assert len(local_calls) == 5

    # 4. OFFLINE_MODE=True on `handshake` -> falls back to LOCAL_MODEL without calling online
    monkeypatch.setattr(settings, "OFFLINE_MODE", True)
    offline_mode_res = router.generate(
        user_id=user_a["id"],
        prompt="Coordinate dinner arrival time",
        task_type="handshake",
    )
    assert offline_mode_res["tier"] == "local_fallback"
    assert offline_mode_res["provider"] == "local"
    assert offline_mode_res["model"] == settings.LOCAL_MODEL
    assert offline_mode_res["offline"] is True
    assert len(online_calls) == 6  # Online caller was NOT invoked
    assert len(local_calls) == 6

