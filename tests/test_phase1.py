from datetime import datetime, timezone
import numpy as np
import pytest
from config.settings import settings
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from memory.memory_manager import MemoryManager, generate_deterministic_embedding


@pytest.fixture(scope="module")
def memory_manager() -> MemoryManager:
    mm = MemoryManager()
    mm.initialize()
    # Clean existing test users if re-running so tests are idempotent
    with mm.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE username IN ('user_a', 'user_b');")
    return mm


@pytest.fixture(scope="module")
def test_users(memory_manager: MemoryManager) -> tuple[dict, dict]:
    persona_a = {
        "tone": "concise, analytical, stoic",
        "style": "bullet-points and direct metrics",
        "motivation_rules": ["highlight deep work streaks", "challenge procrastination directly"],
    }
    persona_b = {
        "tone": "warm, enthusiastic, Socratic coach",
        "style": "narrative encouragement with reflective questions",
        "motivation_rules": ["celebrate small wins", "gentle reminders on overwhelm"],
    }

    user_a = memory_manager.create_user(
        username="user_a",
        display_name="Alice (Architect)",
        persona=persona_a,
    )
    user_b = memory_manager.create_user(
        username="user_b",
        display_name="Bob (Builder)",
        persona=persona_b,
    )
    return user_a, user_b


def test_a_create_two_users_with_different_personas(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """a) Verify creating 2 test users (user_a, user_b) with completely different personas."""
    user_a, user_b = test_users

    assert user_a["id"] != user_b["id"]
    assert user_a["username"] == "user_a"
    assert user_b["username"] == "user_b"

    fetched_a = memory_manager.get_user(user_a["id"])
    fetched_b = memory_manager.get_user(user_b["id"])

    assert fetched_a is not None and fetched_b is not None
    assert fetched_a["persona"]["tone"] == "concise, analytical, stoic"
    assert fetched_b["persona"]["tone"] == "warm, enthusiastic, Socratic coach"
    assert fetched_a["persona"] != fetched_b["persona"]


def test_b_layer1_working_memory_isolation_and_state(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """b) Verify storing and retrieving active state in Layer 1 (RAM Working Memory)."""
    user_a, user_b = test_users

    memory_manager.set_working_state(
        user_id=user_a["id"],
        active_context="Designing distributed kernel scheduler",
        todays_focus="Complete Rust lock-free queue benchmark",
        recent_state={"mood": "focused", "pomodoros_completed": 4},
    )
    memory_manager.set_working_state(
        user_id=user_b["id"],
        active_context="Preparing seed pitch deck",
        todays_focus="Refine financial projections slide",
        recent_state={"mood": "energized", "investor_calls": 2},
    )

    state_a = memory_manager.get_working_state(user_a["id"])
    state_b = memory_manager.get_working_state(user_b["id"])

    assert state_a["active_context"] == "Designing distributed kernel scheduler"
    assert state_a["todays_focus"] == "Complete Rust lock-free queue benchmark"
    assert state_a["recent_state"]["pomodoros_completed"] == 4

    assert state_b["active_context"] == "Preparing seed pitch deck"
    assert state_b["todays_focus"] == "Refine financial projections slide"
    assert state_b["recent_state"]["investor_calls"] == 2
    assert state_a != state_b


def test_c_layer2_tasks_and_layer3_pgvector_cosine_search(memory_manager: MemoryManager, test_users: tuple[dict, dict]):
    """
    c) Verify storing tasks (Layer 2) and vector memories (Layer 3, using deterministic mock
    384-dim embeddings) and performing cosine similarity search via pgvector.
    """
    user_a, user_b = test_users

    # Layer 2: Tasks
    task_a1 = memory_manager.add_task(
        user_id=user_a["id"],
        title="Audit pgvector HNSW index parameters",
        description="Check m and ef_construction settings",
        status="in_progress",
        due_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        priority=1,
    )
    task_b1 = memory_manager.add_task(
        user_id=user_b["id"],
        title="Send pitch deck to Sequoia partner",
        description="Include Q4 ARR growth chart",
        status="pending",
        priority=2,
    )

    tasks_a = memory_manager.list_tasks(user_a["id"])
    tasks_b = memory_manager.list_tasks(user_b["id"])

    assert len(tasks_a) == 1
    assert tasks_a[0]["id"] == task_a1["id"]
    assert tasks_a[0]["title"] == "Audit pgvector HNSW index parameters"

    assert len(tasks_b) == 1
    assert tasks_b[0]["id"] == task_b1["id"]
    assert tasks_b[0]["title"] == "Send pitch deck to Sequoia partner"

    # Layer 3: Deterministic 384-dim embeddings & pgvector cosine similarity
    emb_sample = generate_deterministic_embedding("rust systems programming kernel")
    assert emb_sample.shape == (384,)
    assert np.isclose(np.linalg.norm(emb_sample), 1.0, atol=1e-5)

    memory_manager.add_semantic_memory(
        user_id=user_a["id"],
        content="Alice prefers Rust and C++ for low-latency kernel systems programming",
        category="preference",
        importance_score=0.95,
    )
    memory_manager.add_semantic_memory(
        user_id=user_a["id"],
        content="Alice takes espresso at 07:00 before deep coding sessions",
        category="habit",
        importance_score=0.70,
    )

    memory_manager.add_semantic_memory(
        user_id=user_b["id"],
        content="Bob's confidential acquisition target is Project Starlight valued at $45M",
        category="confidential_mna",
        importance_score=0.99,
    )

    results_a = memory_manager.search_semantic_memory(
        user_id=user_a["id"],
        query="Rust kernel systems programming",
        limit=5,
    )
    assert len(results_a) == 2
    assert "Rust" in results_a[0]["content"]
    assert results_a[0]["similarity"] > results_a[1]["similarity"]
    assert results_a[0]["similarity"] > 0.4


def test_d_100_percent_user_isolation_and_path_traversal_protection(
    memory_manager: MemoryManager, test_users: tuple[dict, dict]
):
    """
    d) 100% Isolation Test:
    - Attempting to search user_b's memories using user_a's ID returns zero results.
    - Attempting path traversal (../user_b/secret.txt) from user_a's workspace raises PermissionError.
    """
    user_a, user_b = test_users

    # 1. Cross-user vector search attempt: search for user_b's exact secret using user_a's ID
    secret_query = "Bob's confidential acquisition target is Project Starlight valued at $45M"
    cross_results = memory_manager.search_semantic_memory(
        user_id=user_a["id"],
        query=secret_query,
        category="confidential_mna",
        limit=10,
    )
    assert cross_results == [], "CRITICAL ISOLATION FAILURE: user_a retrieved user_b's semantic memories!"

    # Also verify without category filter that none of user_a's results belong to user_b
    all_a_results = memory_manager.search_semantic_memory(
        user_id=user_a["id"],
        query=secret_query,
        limit=10,
    )
    assert all(r["user_id"] == user_a["id"] for r in all_a_results)
    assert all("Project Starlight" not in r["content"] for r in all_a_results)

    # 2. File Workspace Sandbox & Path Traversal Protection
    ws_a = UserWorkspace("user_a")
    ws_b = UserWorkspace("user_b")

    ws_a.write_text("notes.txt", "Alice private architecture notes")
    ws_b.write_text("secret.txt", "Bob top secret term sheet")

    assert ws_a.read_text("notes.txt") == "Alice private architecture notes"
    assert ws_b.read_text("secret.txt") == "Bob top secret term sheet"

    # Attempt path traversal from user_a to user_b
    with pytest.raises(PermissionError):
        ws_a.read_text("../user_b/secret.txt")

    with pytest.raises(PermissionError):
        ws_a.write_text("../user_b/hacked.txt", "pwned")

    with pytest.raises(PermissionError):
        ws_a.resolve_path("../../etc/passwd")


def test_e_log_file_created_properly():
    """e) Verify log file is created properly inside ~/jarvis/logs/."""
    jarvis_logger.info("Phase 1 verification test suite checking log file existence.")
    log_file = settings.LOG_DIR / settings.LOG_FILE
    assert log_file.exists(), f"Expected log file at {log_file}"
    assert log_file.stat().st_size > 0
    content = log_file.read_text(encoding="utf-8")
    assert "Phase 1" in content or "Initialized PostgreSQL" in content
