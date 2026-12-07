import hashlib
from datetime import datetime
from typing import Any, Sequence
import numpy as np
from config.settings import settings
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from memory.database import DatabaseManager
from memory.working_memory import WorkingMemory


def generate_deterministic_embedding(text: str, dim: int = settings.EMBEDDING_DIM) -> np.ndarray:
    """
    Generates a deterministic unit-normalized 384-dim vector from text so tests and offline operations
    require no external API key. Texts sharing words/tokens will also share vector components
    to naturally reflect cosine similarity.
    """
    vec = np.zeros(dim, dtype=np.float32)
    tokens = [t.strip(".,!?;:\"'()[]{}").lower() for t in text.split() if t.strip()]
    if not tokens:
        tokens = [text.lower()]

    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        seed = int.from_bytes(digest[:8], "little")
        rng = np.random.default_rng(seed)
        vec += rng.standard_normal(dim, dtype=np.float32)

    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


class MemoryManager:
    """
    Unified 3-Layer Memory & Isolation Interface:
    - Layer 1: WorkingMemory (in-RAM cache per user_id)
    - Layer 2: Structured PostgreSQL DB (users, tasks scoped by user_id)
    - Layer 3: pgvector Semantic Memory (vector(384) cosine similarity search scoped by user_id)
    - UserWorkspace: File sandbox per user_id
    """

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        working_memory: WorkingMemory | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.working = working_memory or WorkingMemory()

    def initialize(self) -> None:
        self.db.init_db()

    # -------------------------------------------------------------------------
    # User & Sandbox Access
    # -------------------------------------------------------------------------
    def create_user(
        self,
        username: str,
        display_name: str,
        persona: dict[str, Any],
        telegram_id: int | None = None,
    ) -> dict[str, Any]:
        return self.db.create_user(
            username=username,
            display_name=display_name,
            persona=persona,
            telegram_id=telegram_id,
        )

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        return self.db.get_user(user_id=user_id)

    def get_user_by_telegram_id(self, telegram_id: int) -> dict[str, Any] | None:
        return self.db.get_user_by_telegram_id(telegram_id=telegram_id)

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        return self.db.get_user_by_username(username=username)

    def list_users(self) -> list[dict[str, Any]]:
        return self.db.list_users()

    def append_user_persona_rule(self, user_id: int, rule_text: str) -> dict[str, Any] | None:
        return self.db.append_user_persona_rule(user_id=user_id, rule_text=rule_text)

    def get_workspace(self, user_id: int | str) -> UserWorkspace:
        return UserWorkspace(user_id=user_id)

    # -------------------------------------------------------------------------
    # Layer 1: RAM Working Memory
    # -------------------------------------------------------------------------
    def set_working_state(
        self,
        user_id: int,
        active_context: str | None = None,
        todays_focus: str | None = None,
        recent_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.working.set_active_state(
            user_id=user_id,
            active_context=active_context,
            todays_focus=todays_focus,
            recent_state=recent_state,
        )

    def get_working_state(self, user_id: int) -> dict[str, Any]:
        return self.working.get_active_state(user_id=user_id)

    def set_working_item(self, user_id: int, key: str, value: Any) -> None:
        self.working.set(user_id=user_id, key=key, value=value)

    def get_working_item(self, user_id: int, key: str, default: Any = None) -> Any:
        return self.working.get(user_id=user_id, key=key, default=default)

    # -------------------------------------------------------------------------
    # Layer 2: Structured Tasks
    # -------------------------------------------------------------------------
    def add_task(
        self,
        user_id: int,
        title: str,
        description: str = "",
        status: str = "pending",
        due_at: datetime | None = None,
        priority: int = 3,
    ) -> dict[str, Any]:
        return self.db.create_task(
            user_id=user_id,
            title=title,
            description=description,
            status=status,
            due_at=due_at,
            priority=priority,
        )

    def list_tasks(self, user_id: int, status: str | None = None) -> list[dict[str, Any]]:
        return self.db.get_tasks(user_id=user_id, status=status)

    def update_task_status(self, user_id: int, task_id: int, status: str) -> dict[str, Any] | None:
        return self.db.update_task_status(user_id=user_id, task_id=task_id, status=status)

    # -------------------------------------------------------------------------
    # Layer 3: Semantic Vector Memory
    # -------------------------------------------------------------------------
    def add_semantic_memory(
        self,
        user_id: int,
        content: str,
        category: str = "general",
        importance_score: float = 0.5,
        embedding: Sequence[float] | np.ndarray | None = None,
    ) -> dict[str, Any]:
        vec = (
            generate_deterministic_embedding(content)
            if embedding is None
            else np.asarray(embedding, dtype=np.float32)
        )
        return self.db.store_semantic_memory(
            user_id=user_id,
            content=content,
            embedding=vec,
            category=category,
            importance_score=importance_score,
        )

    def search_semantic_memory(
        self,
        user_id: int,
        query: str | None = None,
        query_embedding: Sequence[float] | np.ndarray | None = None,
        limit: int = 5,
        category: str | None = None,
        min_similarity: float | None = None,
    ) -> list[dict[str, Any]]:
        if query_embedding is None:
            if not query:
                raise ValueError("Either query text or query_embedding must be provided.")
            vec = generate_deterministic_embedding(query)
        else:
            vec = np.asarray(query_embedding, dtype=np.float32)

        return self.db.search_semantic_memories(
            user_id=user_id,
            query_embedding=vec,
            limit=limit,
            category=category,
            min_similarity=min_similarity,
        )

    # -------------------------------------------------------------------------
    # Unified Context Snapshot
    # -------------------------------------------------------------------------
    def get_user_snapshot(self, user_id: int, semantic_query: str | None = None) -> dict[str, Any]:
        """Combines User Profile, Layer 1 Working State, Layer 2 Tasks, and Layer 3 Semantic Memories."""
        user = self.get_user(user_id)
        working_state = self.get_working_state(user_id)
        tasks = self.list_tasks(user_id)
        memories = (
            self.search_semantic_memory(user_id, query=semantic_query, limit=5)
            if semantic_query
            else []
        )
        jarvis_logger.bind(user_id=user_id).debug("Built unified 3-layer memory snapshot")
        return {
            "user": user,
            "working_memory": working_state,
            "tasks": tasks,
            "relevant_memories": memories,
        }
