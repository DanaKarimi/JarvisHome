from contextlib import contextmanager
from datetime import datetime
from typing import Any, Generator, Sequence
import numpy as np
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pgvector.psycopg import register_vector
from config.settings import settings
from core.logger import jarvis_logger


SCHEMA_SQL = f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(100) UNIQUE NULL,
    display_name VARCHAR(150) NOT NULL,
    persona JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    telegram_id BIGINT UNIQUE NULL,
    password_hash TEXT NULL,
    role VARCHAR(30) NOT NULL DEFAULT 'member',
    is_approved BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE users ALTER COLUMN username DROP NOT NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_id BIGINT UNIQUE NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(30) NOT NULL DEFAULT 'member';
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_approved BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE IF NOT EXISTS tasks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    due_at TIMESTAMPTZ NULL,
    priority INTEGER NOT NULL DEFAULT 3,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tasks_user_id ON tasks(user_id);

CREATE TABLE IF NOT EXISTS semantic_memories (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    category VARCHAR(100) NOT NULL DEFAULT 'general',
    importance_score DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    embedding vector({settings.EMBEDDING_DIM}) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_semantic_memories_user_id ON semantic_memories(user_id);

CREATE TABLE IF NOT EXISTS approval_requests (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    reason TEXT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_approval_requests_user_id ON approval_requests(user_id);

CREATE TABLE IF NOT EXISTS user_skills (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(150) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    code TEXT NOT NULL,
    usage_count INTEGER NOT NULL DEFAULT 1,
    is_priority BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(50) NOT NULL DEFAULT 'candidate',
    last_used_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(user_id, name)
);

CREATE INDEX IF NOT EXISTS idx_user_skills_user_id ON user_skills(user_id);

CREATE TABLE IF NOT EXISTS wakeups (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    trigger_at TIMESTAMPTZ NOT NULL,
    reason TEXT NOT NULL,
    context JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    status VARCHAR(50) NOT NULL DEFAULT 'scheduled',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_wakeups_user_id_status ON wakeups(user_id, status, trigger_at);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    dnd_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    dnd_until TIMESTAMPTZ NULL,
    quiet_hours_start INTEGER NOT NULL DEFAULT 23,
    quiet_hours_end INTEGER NOT NULL DEFAULT 7,
    max_proactive_per_hour INTEGER NOT NULL DEFAULT 3
);

CREATE TABLE IF NOT EXISTS thought_traces (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    trigger_type VARCHAR(100) NOT NULL,
    inputs_considered JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    reasoning_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    final_decision TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_thought_traces_user_id ON thought_traces(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS proactive_messages (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    priority VARCHAR(50) NOT NULL DEFAULT 'normal',
    status VARCHAR(50) NOT NULL DEFAULT 'delivered',
    trace_id INTEGER NULL REFERENCES thought_traces(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    delivered_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_proactive_messages_user_id ON proactive_messages(user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS family_board_items (
    id SERIAL PRIMARY KEY,
    item_type VARCHAR(50) NOT NULL,
    title VARCHAR(255) NOT NULL,
    details JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    event_at TIMESTAMPTZ NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_family_board_items_type_status ON family_board_items(item_type, status, event_at);

CREATE TABLE IF NOT EXISTS agent_handshakes (
    id SERIAL PRIMARY KEY,
    from_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    intent VARCHAR(150) NOT NULL,
    raw_request TEXT NOT NULL,
    delivered_prompt TEXT NOT NULL,
    response_text TEXT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    answered_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_handshakes_users ON agent_handshakes(from_user_id, to_user_id, status);

CREATE TABLE IF NOT EXISTS household_events (
    id SERIAL PRIMARY KEY,
    source_app VARCHAR(120) NOT NULL,
    package_name VARCHAR(200) NOT NULL DEFAULT '',
    title VARCHAR(300) NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    event_type VARCHAR(100) NOT NULL DEFAULT 'notification',
    metadata_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_household_events_created_at ON household_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_household_events_event_type ON household_events(event_type, created_at DESC);

CREATE TABLE IF NOT EXISTS iot_devices (
    id SERIAL PRIMARY KEY,
    device_key VARCHAR(120) UNIQUE NOT NULL,
    name VARCHAR(150) NOT NULL,
    room VARCHAR(100) NULL,
    category VARCHAR(50) NOT NULL,
    driver_type VARCHAR(60) NOT NULL,
    autonomy_mode VARCHAR(30) NOT NULL DEFAULT 'autonomous',
    connection_config_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    state_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    is_online BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_iot_devices_room_category ON iot_devices(room, category);

CREATE TABLE IF NOT EXISTS device_state_logs (
    id SERIAL PRIMARY KEY,
    device_key VARCHAR(120) NOT NULL,
    room VARCHAR(100) NULL,
    category VARCHAR(50) NOT NULL,
    previous_state_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    new_state_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    trigger_source VARCHAR(50) NOT NULL DEFAULT 'user',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_device_state_logs_created_at ON device_state_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_device_state_logs_device_key ON device_state_logs(device_key, created_at DESC);

CREATE TABLE IF NOT EXISTS learned_routines (
    id SERIAL PRIMARY KEY,
    pattern_key VARCHAR(200) UNIQUE NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    trigger_condition_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    suggested_action_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    evidence_count INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(30) NOT NULL DEFAULT 'proposed',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_learned_routines_status ON learned_routines(status, confidence DESC);

CREATE TABLE IF NOT EXISTS floorplans (
    id SERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL DEFAULT 'Home Floorplan',
    layout_json JSONB NOT NULL DEFAULT '{{"canvas": {{"width": 1200, "height": 800, "grid_size": 20}}, "rooms": [], "device_pins": []}}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_by INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_floorplans_active ON floorplans(is_active, updated_at DESC);
"""


class DatabaseManager:
    """
    Layer 2 (Structured PostgreSQL) & Layer 3 (pgvector Semantic Memory).
    Every single query strictly requires and filters by user_id.
    """

    def __init__(self, db_url: str = settings.DATABASE_URL):
        self.db_url = db_url

    @staticmethod
    def _require_user_id(user_id: int) -> int:
        if user_id is None or not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            raise ValueError(f"Strict user isolation violation: valid positive int user_id required, got {user_id!r}")
        return user_id

    @staticmethod
    def _normalize_embedding(embedding: Sequence[float] | np.ndarray) -> np.ndarray:
        arr = np.asarray(embedding, dtype=np.float32)
        if arr.shape != (settings.EMBEDDING_DIM,):
            raise ValueError(f"Expected embedding dimension ({settings.EMBEDDING_DIM},), got {arr.shape}")
        return arr

    @contextmanager
    def get_connection(self, register_pgvector: bool = True) -> Generator[psycopg.Connection, None, None]:
        conn = psycopg.connect(self.db_url, row_factory=dict_row)
        try:
            if register_pgvector:
                register_vector(conn)
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Creates the pgvector extension and initializes tables."""
        with self.get_connection(register_pgvector=False) as conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL)
        jarvis_logger.info("Initialized PostgreSQL + pgvector schema (users, tasks, semantic_memories)")

    # -------------------------------------------------------------------------
    # User Management
    # -------------------------------------------------------------------------
    USER_PUBLIC_COLUMNS = "id, username, display_name, persona, telegram_id, role, is_approved, created_at"

    def create_user(
        self,
        username: str,
        display_name: str,
        persona: dict[str, Any],
        telegram_id: int | None = None,
    ) -> dict[str, Any]:
        """Creates or updates a user with their JSONB persona and optional telegram_id."""
        sql = f"""
        INSERT INTO users (username, display_name, persona, telegram_id)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (username) DO UPDATE
        SET display_name = EXCLUDED.display_name,
            persona = EXCLUDED.persona,
            telegram_id = COALESCE(EXCLUDED.telegram_id, users.telegram_id)
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (username, display_name, Jsonb(persona), telegram_id))
                user = cur.fetchone()
                assert user is not None
                jarvis_logger.bind(user_id=user["id"], username=username).info("Created/updated user profile")
                return dict(user)

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = f"SELECT {self.USER_PUBLIC_COLUMNS} FROM users WHERE id = %s;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid,))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        sql = f"SELECT {self.USER_PUBLIC_COLUMNS} FROM users WHERE username = %s;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (username.strip(),))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_user_with_password_by_username(self, username: str) -> dict[str, Any] | None:
        sql = (
            f"SELECT {self.USER_PUBLIC_COLUMNS}, password_hash "
            "FROM users WHERE username = %s;"
        )
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (username.strip(),))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_user_by_telegram_id(self, telegram_id: int) -> dict[str, Any] | None:
        sql = f"SELECT {self.USER_PUBLIC_COLUMNS} FROM users WHERE telegram_id = %s;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (int(telegram_id),))
                row = cur.fetchone()
                return dict(row) if row else None

    def set_user_telegram_id(self, user_id: int, telegram_id: int | None) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = f"""
        UPDATE users
        SET telegram_id = %s
        WHERE id = %s
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (int(telegram_id) if telegram_id is not None else None, uid))
                row = cur.fetchone()
                return dict(row) if row else None

    def update_user_persona(self, user_id: int, persona: dict[str, Any]) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = f"""
        UPDATE users
        SET persona = %s
        WHERE id = %s
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (Jsonb(persona), uid))
                row = cur.fetchone()
                if row:
                    jarvis_logger.bind(user_id=uid).info("Updated user persona in PostgreSQL")
                return dict(row) if row else None

    def append_user_persona_rule(self, user_id: int, rule_text: str) -> dict[str, Any] | None:
        """Appends a permanent rule to `user.persona['rules']` (avoiding duplicates) in PostgreSQL."""
        uid = self._require_user_id(user_id)
        user = self.get_user(uid)
        if not user:
            return None
        persona = dict(user.get("persona") or {})
        rules = list(persona.get("rules") or [])
        cleaned = rule_text.strip()
        if cleaned and cleaned not in rules:
            rules.append(cleaned)
        persona["rules"] = rules
        return self.update_user_persona(uid, persona)

    def list_users(self) -> list[dict[str, Any]]:
        """Lists all registered Jarvis users (used by the system daemon and admin CLI script)."""
        sql = f"""
        SELECT {self.USER_PUBLIC_COLUMNS}
        FROM users
        ORDER BY id ASC;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return [dict(r) for r in cur.fetchall()]

    def count_approved_admins(self) -> int:
        sql = "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_approved = TRUE;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                row = cur.fetchone()
                return int(row["cnt"]) if row else 0

    def register_web_user(
        self,
        username: str,
        password_hash: str,
        display_name: str,
        persona: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Registers a web user without any fixed user limit.
        If zero approved admins exist yet, bootstraps this user as role='admin', is_approved=True;
        otherwise assigns role='member', is_approved=False until approved by an admin.
        """
        clean_username = username.strip()
        clean_display = display_name.strip() or clean_username
        insert_sql = f"""
        INSERT INTO users (username, display_name, persona, password_hash, role, is_approved)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("LOCK TABLE users IN EXCLUSIVE MODE;")
                cur.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_approved = TRUE;")
                row_cnt = cur.fetchone()
                is_first_admin = (int(row_cnt["cnt"]) if row_cnt else 0) == 0
                assigned_role = "admin" if is_first_admin else "member"
                assigned_approved = True if is_first_admin else False
                try:
                    cur.execute(
                        insert_sql,
                        (
                            clean_username,
                            clean_display,
                            Jsonb(persona or {}),
                            password_hash,
                            assigned_role,
                            assigned_approved,
                        ),
                    )
                except psycopg.errors.UniqueViolation as exc:
                    raise ValueError(f"Username '{clean_username}' is already taken.") from exc
                created = cur.fetchone()
                assert created is not None
                jarvis_logger.bind(
                    user_id=created["id"],
                    username=clean_username,
                    role=assigned_role,
                    is_approved=assigned_approved,
                ).info("Registered web user")
                return dict(created)

    def set_user_approval(self, target_user_id: int, is_approved: bool = True) -> dict[str, Any] | None:
        uid = self._require_user_id(target_user_id)
        sql = f"""
        UPDATE users
        SET is_approved = %s
        WHERE id = %s
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (bool(is_approved), uid))
                row = cur.fetchone()
                if row:
                    jarvis_logger.bind(target_user_id=uid, is_approved=bool(is_approved)).info(
                        "Updated user approval status"
                    )
                return dict(row) if row else None

    def set_user_role(self, target_user_id: int, role: str) -> dict[str, Any] | None:
        uid = self._require_user_id(target_user_id)
        normalized_role = role.strip().lower()
        if normalized_role not in {"admin", "member", "kiosk"}:
            raise ValueError(f"Invalid role '{role}'. Must be one of: admin, member, kiosk.")
        sql = f"""
        UPDATE users
        SET role = %s
        WHERE id = %s
        RETURNING {self.USER_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (normalized_role, uid))
                row = cur.fetchone()
                if row:
                    jarvis_logger.bind(target_user_id=uid, role=normalized_role).info("Updated user role")
                return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Layer 2: Tasks (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def create_task(
        self,
        user_id: int,
        title: str,
        description: str = "",
        status: str = "pending",
        due_at: datetime | None = None,
        priority: int = 3,
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        sql = """
        INSERT INTO tasks (user_id, title, description, status, due_at, priority)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, user_id, title, description, status, due_at, priority, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, title, description, status, due_at, priority))
                task = cur.fetchone()
                assert task is not None
                jarvis_logger.bind(user_id=uid, task_id=task["id"]).info("Created task in Layer 2 DB")
                return dict(task)

    def get_tasks(self, user_id: int, status: str | None = None) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status:
                    sql = """
                    SELECT id, user_id, title, description, status, due_at, priority, created_at
                    FROM tasks
                    WHERE user_id = %s AND status = %s
                    ORDER BY priority ASC, created_at DESC;
                    """
                    cur.execute(sql, (uid, status))
                else:
                    sql = """
                    SELECT id, user_id, title, description, status, due_at, priority, created_at
                    FROM tasks
                    WHERE user_id = %s
                    ORDER BY priority ASC, created_at DESC;
                    """
                    cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    def update_task_status(self, user_id: int, task_id: int, status: str) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = """
        UPDATE tasks
        SET status = %s
        WHERE id = %s AND user_id = %s
        RETURNING id, user_id, title, description, status, due_at, priority, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (status, task_id, uid))
                row = cur.fetchone()
                return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Layer 3: Semantic Memories via pgvector (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def store_semantic_memory(
        self,
        user_id: int,
        content: str,
        embedding: Sequence[float] | np.ndarray,
        category: str = "general",
        importance_score: float = 0.5,
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        vec = self._normalize_embedding(embedding)
        sql = """
        INSERT INTO semantic_memories (user_id, content, category, importance_score, embedding)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, user_id, content, category, importance_score, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, content, category, float(importance_score), vec))
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(user_id=uid, memory_id=row["id"], category=category).info(
                    "Stored vector memory in Layer 3 pgvector"
                )
                return dict(row)

    def search_semantic_memories(
        self,
        user_id: int,
        query_embedding: Sequence[float] | np.ndarray,
        limit: int = 5,
        category: str | None = None,
        min_similarity: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Performs cosine similarity search via pgvector `<=>` operator,
        strictly filtered by `WHERE user_id = %s`.
        """
        uid = self._require_user_id(user_id)
        vec = self._normalize_embedding(query_embedding)

        params: list[Any] = [vec, uid]
        where_clauses = ["user_id = %s"]

        if category is not None:
            where_clauses.append("category = %s")
            params.append(category)

        if min_similarity is not None:
            where_clauses.append("(1 - (embedding <=> %s)) >= %s")
            params.extend([vec, float(min_similarity)])

        params.extend([vec, int(limit)])
        where_sql = " AND ".join(where_clauses)

        sql = f"""
        SELECT
            id,
            user_id,
            content,
            category,
            importance_score,
            created_at,
            (1 - (embedding <=> %s)) AS similarity
        FROM semantic_memories
        WHERE {where_sql}
        ORDER BY embedding <=> %s ASC
        LIMIT %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = [dict(r) for r in cur.fetchall()]
                jarvis_logger.bind(user_id=uid, result_count=len(rows)).debug(
                    "Executed Layer 3 pgvector cosine similarity search"
                )
                return rows

    # -------------------------------------------------------------------------
    # Phase 2: Guardrail Approval Requests (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def create_approval_request(
        self,
        user_id: int,
        action: str,
        reason: str,
        status: str = "pending",
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        sql = """
        INSERT INTO approval_requests (user_id, action, reason, status)
        VALUES (%s, %s, %s, %s)
        RETURNING id, user_id, action, reason, status, created_at, resolved_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, action, reason, status))
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(
                    user_id=uid, approval_id=row["id"], action=action
                ).warning("Created RED-light approval request in PostgreSQL")
                return dict(row)

    def get_approval_requests(
        self, user_id: int, status: str | None = None
    ) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status:
                    sql = """
                    SELECT id, user_id, action, reason, status, created_at, resolved_at
                    FROM approval_requests
                    WHERE user_id = %s AND status = %s
                    ORDER BY created_at DESC;
                    """
                    cur.execute(sql, (uid, status))
                else:
                    sql = """
                    SELECT id, user_id, action, reason, status, created_at, resolved_at
                    FROM approval_requests
                    WHERE user_id = %s
                    ORDER BY created_at DESC;
                    """
                    cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    def get_approval_request_by_id(self, approval_id: int) -> dict[str, Any] | None:
        sql = """
        SELECT id, user_id, action, reason, status, created_at, resolved_at
        FROM approval_requests
        WHERE id = %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (int(approval_id),))
                row = cur.fetchone()
                return dict(row) if row else None

    def update_approval_status(
        self, user_id: int, approval_id: int, status: str
    ) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = """
        UPDATE approval_requests
        SET status = %s, resolved_at = NOW()
        WHERE id = %s AND user_id = %s
        RETURNING id, user_id, action, reason, status, created_at, resolved_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (status, approval_id, uid))
                row = cur.fetchone()
                return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Phase 3: Thought Traces (X-Ray Mind, Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def create_thought_trace(
        self,
        user_id: int,
        trigger_type: str,
        inputs_considered: dict[str, Any],
        reasoning_steps: list[str] | dict[str, Any] | str,
        final_decision: str,
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        if isinstance(reasoning_steps, str):
            steps_payload: Any = [reasoning_steps]
        else:
            steps_payload = reasoning_steps

        sql = """
        INSERT INTO thought_traces (user_id, trigger_type, inputs_considered, reasoning_steps, final_decision)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, user_id, trigger_type, inputs_considered, reasoning_steps, final_decision, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (uid, trigger_type, Jsonb(inputs_considered), Jsonb(steps_payload), final_decision),
                )
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(user_id=uid, trace_id=row["id"], trigger_type=trigger_type).info(
                    "Recorded ThoughtTrace in PostgreSQL"
                )
                return dict(row)

    def get_thought_traces(self, user_id: int, limit: int = 5) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        sql = """
        SELECT id, user_id, trigger_type, inputs_considered, reasoning_steps, final_decision, created_at
        FROM thought_traces
        WHERE user_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, int(limit)))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 3: User Preferences & Anti-Spam Governor (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def get_user_preferences(self, user_id: int) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        insert_sql = """
        INSERT INTO user_preferences (user_id)
        VALUES (%s)
        ON CONFLICT (user_id) DO NOTHING;
        """
        select_sql = """
        SELECT user_id, dnd_enabled, dnd_until, quiet_hours_start, quiet_hours_end, max_proactive_per_hour
        FROM user_preferences
        WHERE user_id = %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(insert_sql, (uid,))
                cur.execute(select_sql, (uid,))
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    def upsert_user_preferences(
        self,
        user_id: int,
        dnd_enabled: bool | None = None,
        dnd_until: datetime | None = None,
        clear_dnd_until: bool = False,
        quiet_hours_start: int | None = None,
        quiet_hours_end: int | None = None,
        max_proactive_per_hour: int | None = None,
    ) -> dict[str, Any]:
        current = self.get_user_preferences(user_id)
        uid = current["user_id"]
        new_dnd_enabled = current["dnd_enabled"] if dnd_enabled is None else bool(dnd_enabled)
        if clear_dnd_until:
            new_dnd_until = None
        else:
            new_dnd_until = current["dnd_until"] if dnd_until is None else dnd_until
        new_q_start = current["quiet_hours_start"] if quiet_hours_start is None else int(quiet_hours_start)
        new_q_end = current["quiet_hours_end"] if quiet_hours_end is None else int(quiet_hours_end)
        new_max_hour = (
            current["max_proactive_per_hour"]
            if max_proactive_per_hour is None
            else int(max_proactive_per_hour)
        )

        sql = """
        UPDATE user_preferences
        SET dnd_enabled = %s,
            dnd_until = %s,
            quiet_hours_start = %s,
            quiet_hours_end = %s,
            max_proactive_per_hour = %s
        WHERE user_id = %s
        RETURNING user_id, dnd_enabled, dnd_until, quiet_hours_start, quiet_hours_end, max_proactive_per_hour;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (new_dnd_enabled, new_dnd_until, new_q_start, new_q_end, new_max_hour, uid),
                )
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    # -------------------------------------------------------------------------
    # Phase 3: Proactive Messages (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def create_proactive_message(
        self,
        user_id: int,
        content: str,
        priority: str = "normal",
        status: str = "delivered",
        trace_id: int | None = None,
        delivered_at: datetime | None = None,
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        sql = """
        INSERT INTO proactive_messages (user_id, content, priority, status, trace_id, delivered_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, user_id, content, priority, status, trace_id, created_at, delivered_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, content, priority, status, trace_id, delivered_at))
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    def count_recent_delivered_proactive_messages(
        self, user_id: int, since: datetime
    ) -> int:
        uid = self._require_user_id(user_id)
        sql = """
        SELECT COUNT(*) AS cnt
        FROM proactive_messages
        WHERE user_id = %s
          AND status = 'delivered'
          AND delivered_at >= %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, since))
                row = cur.fetchone()
                return int(row["cnt"]) if row else 0

    def get_proactive_messages(
        self, user_id: int, status: str | None = None
    ) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status:
                    sql = """
                    SELECT id, user_id, content, priority, status, trace_id, created_at, delivered_at
                    FROM proactive_messages
                    WHERE user_id = %s AND status = %s
                    ORDER BY created_at ASC, id ASC;
                    """
                    cur.execute(sql, (uid, status))
                else:
                    sql = """
                    SELECT id, user_id, content, priority, status, trace_id, created_at, delivered_at
                    FROM proactive_messages
                    WHERE user_id = %s
                    ORDER BY created_at ASC, id ASC;
                    """
                    cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    def mark_queued_messages_delivered(
        self, user_id: int, delivered_at: datetime
    ) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        sql = """
        UPDATE proactive_messages
        SET status = 'delivered',
            delivered_at = %s
        WHERE user_id = %s AND status = 'queued'
        RETURNING id, user_id, content, priority, status, trace_id, created_at, delivered_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (delivered_at, uid))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 3: Self-Wakeups (Strictly Scoped by user_id)
    # -------------------------------------------------------------------------
    def schedule_wakeup(
        self,
        user_id: int,
        trigger_at: datetime,
        reason: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uid = self._require_user_id(user_id)
        sql = """
        INSERT INTO wakeups (user_id, trigger_at, reason, context, status)
        VALUES (%s, %s, %s, %s, 'scheduled')
        RETURNING id, user_id, trigger_at, reason, context, status, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, trigger_at, reason, Jsonb(context or {})))
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(
                    user_id=uid, wakeup_id=row["id"], trigger_at=str(trigger_at)
                ).info("Scheduled self-wakeup in PostgreSQL")
                return dict(row)

    def get_due_wakeups(
        self, now: datetime, user_id: int | None = None
    ) -> list[dict[str, Any]]:
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    uid = self._require_user_id(user_id)
                    sql = """
                    SELECT id, user_id, trigger_at, reason, context, status, created_at
                    FROM wakeups
                    WHERE user_id = %s AND status = 'scheduled' AND trigger_at <= %s
                    ORDER BY trigger_at ASC, id ASC;
                    """
                    cur.execute(sql, (uid, now))
                else:
                    sql = """
                    SELECT id, user_id, trigger_at, reason, context, status, created_at
                    FROM wakeups
                    WHERE status = 'scheduled' AND trigger_at <= %s
                    ORDER BY trigger_at ASC, id ASC;
                    """
                    cur.execute(sql, (now,))
                return [dict(r) for r in cur.fetchall()]

    def update_wakeup_status(
        self, user_id: int, wakeup_id: int, status: str
    ) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = """
        UPDATE wakeups
        SET status = %s
        WHERE id = %s AND user_id = %s
        RETURNING id, user_id, trigger_at, reason, context, status, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (status, wakeup_id, uid))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_wakeups(self, user_id: int, status: str | None = None) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status:
                    sql = """
                    SELECT id, user_id, trigger_at, reason, context, status, created_at
                    FROM wakeups
                    WHERE user_id = %s AND status = %s
                    ORDER BY trigger_at ASC, id ASC;
                    """
                    cur.execute(sql, (uid, status))
                else:
                    sql = """
                    SELECT id, user_id, trigger_at, reason, context, status, created_at
                    FROM wakeups
                    WHERE user_id = %s
                    ORDER BY trigger_at ASC, id ASC;
                    """
                    cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 3: Smart Forgetting (Low-Importance Old Memory Pruning)
    # -------------------------------------------------------------------------
    def prune_low_importance_memories(
        self,
        user_id: int,
        max_importance_score: float = 0.35,
        older_than_days: int = 14,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        sql = """
        DELETE FROM semantic_memories
        WHERE user_id = %s
          AND importance_score < %s
          AND created_at < (COALESCE(%s, NOW()) - (%s * INTERVAL '1 day'))
        RETURNING id, user_id, content, category, importance_score, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, float(max_importance_score), now, int(older_than_days)))
                pruned = [dict(r) for r in cur.fetchall()]
                jarvis_logger.bind(
                    user_id=uid,
                    pruned_count=len(pruned),
                    threshold=max_importance_score,
                    older_than_days=older_than_days,
                ).info("Smart Forgetting pruned old low-importance semantic memories")
                return pruned

    def list_semantic_memories(self, user_id: int) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        sql = """
        SELECT id, user_id, content, category, importance_score, created_at
        FROM semantic_memories
        WHERE user_id = %s
        ORDER BY importance_score DESC, created_at DESC;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 4: Shared Family Board (`family_board_items`)
    # -------------------------------------------------------------------------
    def create_family_board_item(
        self,
        created_by_user_id: int,
        item_type: str,
        title: str,
        details: dict[str, Any] | None = None,
        event_at: datetime | None = None,
        status: str = "active",
    ) -> dict[str, Any]:
        uid = self._require_user_id(created_by_user_id)
        sql = """
        INSERT INTO family_board_items (item_type, title, details, created_by_user_id, event_at, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, item_type, title, details, created_by_user_id, event_at, status, created_at, updated_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (item_type.strip().lower(), title, Jsonb(details or {}), uid, event_at, status),
                )
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(
                    user_id=uid, item_id=row["id"], item_type=item_type
                ).info("Created item on SharedFamilyBoard")
                return dict(row)

    def get_family_board_items(
        self,
        item_type: str | None = None,
        status: str | None = "active",
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if item_type is not None:
            clauses.append("item_type = %s")
            params.append(item_type.strip().lower())
        if status is not None:
            clauses.append("status = %s")
            params.append(status.strip().lower())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT id, item_type, title, details, created_by_user_id, event_at, status, created_at, updated_at
        FROM family_board_items
        {where_sql}
        ORDER BY COALESCE(event_at, created_at) ASC, id ASC;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                return [dict(r) for r in cur.fetchall()]

    def update_family_board_item_status(
        self,
        user_id: int,
        item_id: int,
        status: str,
    ) -> dict[str, Any] | None:
        uid = self._require_user_id(user_id)
        sql = """
        UPDATE family_board_items
        SET status = %s,
            updated_at = NOW()
        WHERE id = %s
        RETURNING id, item_type, title, details, created_by_user_id, event_at, status, created_at, updated_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (status.strip().lower(), int(item_id)))
                row = cur.fetchone()
                if row:
                    jarvis_logger.bind(
                        user_id=uid, item_id=item_id, status=status
                    ).info("Updated SharedFamilyBoard item status")
                return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Phase 4: Inter-Agent Handshakes (`agent_handshakes`)
    # -------------------------------------------------------------------------
    def create_agent_handshake(
        self,
        from_user_id: int,
        to_user_id: int,
        intent: str,
        raw_request: str,
        delivered_prompt: str,
        status: str = "pending",
    ) -> dict[str, Any]:
        from_uid = self._require_user_id(from_user_id)
        to_uid = self._require_user_id(to_user_id)
        sql = """
        INSERT INTO agent_handshakes (
            from_user_id, to_user_id, intent, raw_request, delivered_prompt, status
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, from_user_id, to_user_id, intent, raw_request, delivered_prompt,
                  response_text, status, created_at, answered_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (from_uid, to_uid, intent, raw_request, delivered_prompt, status),
                )
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    def get_agent_handshake(self, handshake_id: int) -> dict[str, Any] | None:
        sql = """
        SELECT id, from_user_id, to_user_id, intent, raw_request, delivered_prompt,
               response_text, status, created_at, answered_at
        FROM agent_handshakes
        WHERE id = %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (int(handshake_id),))
                row = cur.fetchone()
                return dict(row) if row else None

    def update_agent_handshake_response(
        self,
        handshake_id: int,
        responder_user_id: int,
        response_text: str,
        status: str = "answered",
    ) -> dict[str, Any] | None:
        resp_uid = self._require_user_id(responder_user_id)
        sql = """
        UPDATE agent_handshakes
        SET response_text = %s,
            status = %s,
            answered_at = NOW()
        WHERE id = %s AND to_user_id = %s
        RETURNING id, from_user_id, to_user_id, intent, raw_request, delivered_prompt,
                  response_text, status, created_at, answered_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (response_text, status, int(handshake_id), resp_uid))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_agent_handshakes_for_user(
        self,
        user_id: int,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        uid = self._require_user_id(user_id)
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status:
                    sql = """
                    SELECT id, from_user_id, to_user_id, intent, raw_request, delivered_prompt,
                           response_text, status, created_at, answered_at
                    FROM agent_handshakes
                    WHERE (from_user_id = %s OR to_user_id = %s) AND status = %s
                    ORDER BY created_at DESC, id DESC;
                    """
                    cur.execute(sql, (uid, uid, status))
                else:
                    sql = """
                    SELECT id, from_user_id, to_user_id, intent, raw_request, delivered_prompt,
                           response_text, status, created_at, answered_at
                    FROM agent_handshakes
                    WHERE from_user_id = %s OR to_user_id = %s
                    ORDER BY created_at DESC, id DESC;
                    """
                    cur.execute(sql, (uid, uid))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 1 Web Core: Household Events (`household_events`)
    # -------------------------------------------------------------------------
    def create_household_event(
        self,
        source_app: str,
        package_name: str,
        title: str,
        body: str,
        event_type: str = "notification",
        metadata_json: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        sql = """
        INSERT INTO household_events (
            source_app, package_name, title, body, event_type, metadata_json, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))
        RETURNING id, source_app, package_name, title, body, event_type, metadata_json, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        source_app.strip(),
                        package_name.strip(),
                        title.strip(),
                        body.strip(),
                        event_type.strip().lower(),
                        Jsonb(metadata_json or {}),
                        created_at,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(
                    event_id=row["id"],
                    source_app=row["source_app"],
                    event_type=row["event_type"],
                ).info("Stored household event in PostgreSQL")
                return dict(row)

    def list_household_events(
        self,
        limit: int = 25,
        event_type: str | None = None,
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 1000))
        clauses: list[str] = []
        params: list[Any] = []
        if event_type is not None:
            clauses.append("event_type = %s")
            params.append(event_type.strip().lower())
        if since is not None:
            clauses.append("created_at >= %s")
            params.append(since)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(safe_limit)
        sql = f"""
        SELECT id, source_app, package_name, title, body, event_type, metadata_json, created_at
        FROM household_events
        {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 2 IoT: Devices, State Logs, and Learned Routines
    # -------------------------------------------------------------------------
    IOT_VALID_CATEGORIES = {"light", "switch", "tv", "lock", "climate", "presence_sensor"}
    IOT_VALID_DRIVERS = {"tuya_lan", "wifi_tv", "tablet_lock_bridge", "presence_hook"}
    IOT_VALID_AUTONOMY_MODES = {"autonomous", "observe_only"}
    IOT_VALID_TRIGGER_SOURCES = {"user", "jarvis_auto", "physical_or_external", "sensor"}
    IOT_VALID_ROUTINE_STATUSES = {"proposed", "approved", "rejected"}
    IOT_PUBLIC_COLUMNS = (
        "id, device_key, name, room, category, driver_type, "
        "autonomy_mode, state_json, is_online, updated_at"
    )

    def upsert_iot_device(
        self,
        device_key: str,
        name: str,
        category: str,
        driver_type: str,
        room: str | None = None,
        autonomy_mode: str = "autonomous",
        connection_config_json: dict[str, Any] | None = None,
        state_json: dict[str, Any] | None = None,
        is_online: bool = False,
    ) -> dict[str, Any]:
        cat = category.strip().lower()
        drv = driver_type.strip().lower()
        mode = autonomy_mode.strip().lower()
        if cat not in self.IOT_VALID_CATEGORIES:
            raise ValueError(f"Invalid category '{category}'. Expected one of {sorted(self.IOT_VALID_CATEGORIES)}")
        if drv not in self.IOT_VALID_DRIVERS:
            raise ValueError(f"Invalid driver_type '{driver_type}'. Expected one of {sorted(self.IOT_VALID_DRIVERS)}")
        if mode not in self.IOT_VALID_AUTONOMY_MODES:
            raise ValueError(
                f"Invalid autonomy_mode '{autonomy_mode}'. Expected one of {sorted(self.IOT_VALID_AUTONOMY_MODES)}"
            )

        clean_key = device_key.strip()
        clean_room = room.strip() if room and room.strip() else None
        sql = f"""
        INSERT INTO iot_devices (
            device_key, name, room, category, driver_type, autonomy_mode,
            connection_config_json, state_json, is_online, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        ON CONFLICT (device_key) DO UPDATE
        SET name = EXCLUDED.name,
            room = EXCLUDED.room,
            category = EXCLUDED.category,
            driver_type = EXCLUDED.driver_type,
            autonomy_mode = EXCLUDED.autonomy_mode,
            connection_config_json = CASE
                WHEN EXCLUDED.connection_config_json = '{{}}'::jsonb
                THEN iot_devices.connection_config_json
                ELSE EXCLUDED.connection_config_json
            END,
            state_json = CASE
                WHEN EXCLUDED.state_json = '{{}}'::jsonb
                THEN iot_devices.state_json
                ELSE EXCLUDED.state_json
            END,
            is_online = EXCLUDED.is_online,
            updated_at = NOW()
        RETURNING {self.IOT_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        clean_key,
                        name.strip(),
                        clean_room,
                        cat,
                        drv,
                        mode,
                        Jsonb(connection_config_json or {}),
                        Jsonb(state_json or {}),
                        bool(is_online),
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                jarvis_logger.bind(
                    device_key=clean_key,
                    category=cat,
                    driver_type=drv,
                    autonomy_mode=mode,
                ).info("Upserted IoT device in PostgreSQL")
                return dict(row)

    def get_iot_device(
        self,
        device_key: str,
        include_connection_config: bool = False,
    ) -> dict[str, Any] | None:
        cols = (
            f"{self.IOT_PUBLIC_COLUMNS}, connection_config_json"
            if include_connection_config
            else self.IOT_PUBLIC_COLUMNS
        )
        sql = f"SELECT {cols} FROM iot_devices WHERE device_key = %s;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (device_key.strip(),))
                row = cur.fetchone()
                return dict(row) if row else None

    def list_iot_devices(
        self,
        room: str | None = None,
        category: str | None = None,
        include_connection_config: bool = False,
    ) -> list[dict[str, Any]]:
        cols = (
            f"{self.IOT_PUBLIC_COLUMNS}, connection_config_json"
            if include_connection_config
            else self.IOT_PUBLIC_COLUMNS
        )
        clauses: list[str] = []
        params: list[Any] = []
        if room is not None:
            clauses.append("LOWER(COALESCE(room, '')) = LOWER(%s)")
            params.append(room.strip())
        if category is not None:
            clauses.append("category = %s")
            params.append(category.strip().lower())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {cols} FROM iot_devices {where_sql} ORDER BY id ASC;"
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                return [dict(r) for r in cur.fetchall()]

    def update_iot_device_metadata(
        self,
        device_key: str,
        name: str | None = None,
        room: str | None = None,
        clear_room: bool = False,
        autonomy_mode: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_iot_device(device_key, include_connection_config=False)
        if not existing:
            return None
        new_name = name.strip() if name is not None else existing["name"]
        if clear_room:
            new_room = None
        elif room is not None:
            new_room = room.strip() or None
        else:
            new_room = existing["room"]

        new_mode = existing["autonomy_mode"]
        if autonomy_mode is not None:
            mode = autonomy_mode.strip().lower()
            if mode not in self.IOT_VALID_AUTONOMY_MODES:
                raise ValueError(
                    f"Invalid autonomy_mode '{autonomy_mode}'. Expected one of {sorted(self.IOT_VALID_AUTONOMY_MODES)}"
                )
            new_mode = mode

        sql = f"""
        UPDATE iot_devices
        SET name = %s,
            room = %s,
            autonomy_mode = %s,
            updated_at = NOW()
        WHERE device_key = %s
        RETURNING {self.IOT_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (new_name, new_room, new_mode, device_key.strip()))
                row = cur.fetchone()
                return dict(row) if row else None

    def update_iot_device_state(
        self,
        device_key: str,
        state_json: dict[str, Any],
        is_online: bool = True,
    ) -> dict[str, Any] | None:
        sql = f"""
        UPDATE iot_devices
        SET state_json = %s,
            is_online = %s,
            updated_at = NOW()
        WHERE device_key = %s
        RETURNING {self.IOT_PUBLIC_COLUMNS};
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (Jsonb(state_json), bool(is_online), device_key.strip()))
                row = cur.fetchone()
                return dict(row) if row else None

    def insert_device_state_log(
        self,
        device_key: str,
        category: str,
        previous_state_json: dict[str, Any],
        new_state_json: dict[str, Any],
        trigger_source: str = "user",
        room: str | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        src = trigger_source.strip().lower()
        if src not in self.IOT_VALID_TRIGGER_SOURCES:
            raise ValueError(
                f"Invalid trigger_source '{trigger_source}'. Expected one of {sorted(self.IOT_VALID_TRIGGER_SOURCES)}"
            )
        sql = """
        INSERT INTO device_state_logs (
            device_key, room, category, previous_state_json, new_state_json, trigger_source, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))
        RETURNING id, device_key, room, category, previous_state_json, new_state_json, trigger_source, created_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        device_key.strip(),
                        room.strip() if room and room.strip() else None,
                        category.strip().lower(),
                        Jsonb(previous_state_json),
                        Jsonb(new_state_json),
                        src,
                        created_at,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    def list_device_state_logs(
        self,
        limit: int = 200,
        device_key: str | None = None,
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 1000))
        clauses: list[str] = []
        params: list[Any] = []
        if device_key is not None:
            clauses.append("device_key = %s")
            params.append(device_key.strip())
        if since is not None:
            clauses.append("created_at >= %s")
            params.append(since)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(safe_limit)
        sql = f"""
        SELECT id, device_key, room, category, previous_state_json, new_state_json, trigger_source, created_at
        FROM device_state_logs
        {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                return [dict(r) for r in cur.fetchall()]

    def upsert_learned_routine(
        self,
        pattern_key: str,
        title: str,
        description: str,
        trigger_condition_json: dict[str, Any],
        suggested_action_json: dict[str, Any],
        confidence: float,
        evidence_count: int,
    ) -> dict[str, Any]:
        """
        Upserts a learned routine as 'proposed', preserving existing 'approved' or 'rejected'
        decisions if the same pattern_key is rediscovered.
        """
        sql = """
        INSERT INTO learned_routines (
            pattern_key, title, description, trigger_condition_json,
            suggested_action_json, confidence, evidence_count, status, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'proposed', NOW())
        ON CONFLICT (pattern_key) DO UPDATE
        SET title = EXCLUDED.title,
            description = EXCLUDED.description,
            trigger_condition_json = EXCLUDED.trigger_condition_json,
            suggested_action_json = EXCLUDED.suggested_action_json,
            confidence = EXCLUDED.confidence,
            evidence_count = EXCLUDED.evidence_count,
            status = CASE
                WHEN learned_routines.status IN ('approved', 'rejected')
                THEN learned_routines.status
                ELSE 'proposed'
            END,
            updated_at = NOW()
        RETURNING id, pattern_key, title, description, trigger_condition_json,
                  suggested_action_json, confidence, evidence_count, status, created_at, updated_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        pattern_key.strip(),
                        title.strip(),
                        description.strip(),
                        Jsonb(trigger_condition_json),
                        Jsonb(suggested_action_json),
                        float(confidence),
                        int(evidence_count),
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                return dict(row)

    def list_learned_routines(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                if status is not None:
                    st = status.strip().lower()
                    if st not in self.IOT_VALID_ROUTINE_STATUSES:
                        raise ValueError(f"Invalid routine status '{status}'")
                    sql = """
                    SELECT id, pattern_key, title, description, trigger_condition_json,
                           suggested_action_json, confidence, evidence_count, status, created_at, updated_at
                    FROM learned_routines
                    WHERE status = %s
                    ORDER BY confidence DESC, updated_at DESC;
                    """
                    cur.execute(sql, (st,))
                else:
                    sql = """
                    SELECT id, pattern_key, title, description, trigger_condition_json,
                           suggested_action_json, confidence, evidence_count, status, created_at, updated_at
                    FROM learned_routines
                    ORDER BY confidence DESC, updated_at DESC;
                    """
                    cur.execute(sql)
                return [dict(r) for r in cur.fetchall()]

    def get_learned_routine(self, routine_id: int) -> dict[str, Any] | None:
        sql = """
        SELECT id, pattern_key, title, description, trigger_condition_json,
               suggested_action_json, confidence, evidence_count, status, created_at, updated_at
        FROM learned_routines
        WHERE id = %s;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (int(routine_id),))
                row = cur.fetchone()
                return dict(row) if row else None

    def update_learned_routine_status(
        self,
        routine_id: int,
        status: str,
    ) -> dict[str, Any] | None:
        st = status.strip().lower()
        if st not in self.IOT_VALID_ROUTINE_STATUSES:
            raise ValueError(f"Invalid routine status '{status}'. Expected one of {sorted(self.IOT_VALID_ROUTINE_STATUSES)}")
        sql = """
        UPDATE learned_routines
        SET status = %s,
            updated_at = NOW()
        WHERE id = %s
        RETURNING id, pattern_key, title, description, trigger_condition_json,
                  suggested_action_json, confidence, evidence_count, status, created_at, updated_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (st, int(routine_id)))
                row = cur.fetchone()
                return dict(row) if row else None

    # -------------------------------------------------------------------------
    # Floorplan Persistence (Phase 3 — Zero Hardcoded House Templates)
    # -------------------------------------------------------------------------
    @staticmethod
    def default_empty_floorplan_layout() -> dict[str, Any]:
        """Return an empty editable 2D canvas layout with zero hardcoded rooms."""
        return {
            "canvas": {"width": 1200, "height": 800, "grid_size": 20},
            "rooms": [],
            "device_pins": [],
        }

    @classmethod
    def _normalize_floorplan_layout(cls, layout_json: dict[str, Any] | None) -> dict[str, Any]:
        base = cls.default_empty_floorplan_layout()
        if not isinstance(layout_json, dict):
            return base
        canvas_raw = layout_json.get("canvas")
        canvas = dict(base["canvas"])
        if isinstance(canvas_raw, dict):
            for key in ("width", "height", "grid_size"):
                val = canvas_raw.get(key)
                if isinstance(val, (int, float)) and val > 0:
                    canvas[key] = int(val)
        rooms = list(layout_json.get("rooms")) if isinstance(layout_json.get("rooms"), list) else []
        device_pins = (
            list(layout_json.get("device_pins"))
            if isinstance(layout_json.get("device_pins"), list)
            else []
        )
        return {
            "canvas": canvas,
            "rooms": rooms,
            "device_pins": device_pins,
        }

    def get_active_floorplan(self) -> dict[str, Any]:
        """
        Return the active floorplan row from PostgreSQL, or a non-persisted
        empty editable canvas default when none exists yet.
        """
        sql = """
        SELECT id, name, layout_json, is_active, updated_by, updated_at
        FROM floorplans
        WHERE is_active = TRUE
        ORDER BY updated_at DESC, id DESC
        LIMIT 1;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                row = cur.fetchone()
                if not row:
                    return {
                        "id": None,
                        "name": "Home Floorplan",
                        "layout_json": self.default_empty_floorplan_layout(),
                        "is_active": True,
                        "updated_by": None,
                        "updated_at": None,
                    }
                data = dict(row)
                data["layout_json"] = self._normalize_floorplan_layout(data.get("layout_json"))
                return data

    def save_active_floorplan(
        self,
        layout_json: dict[str, Any],
        name: str = "Home Floorplan",
        updated_by: int | None = None,
    ) -> dict[str, Any]:
        """Persist or update the active floorplan layout atomically."""
        normalized_layout = self._normalize_floorplan_layout(layout_json)
        clean_name = (name or "Home Floorplan").strip() or "Home Floorplan"
        select_sql = """
        SELECT id
        FROM floorplans
        WHERE is_active = TRUE
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
        FOR UPDATE;
        """
        update_sql = """
        UPDATE floorplans
        SET name = %s,
            layout_json = %s,
            updated_by = %s,
            updated_at = NOW()
        WHERE id = %s
        RETURNING id, name, layout_json, is_active, updated_by, updated_at;
        """
        insert_sql = """
        INSERT INTO floorplans (name, layout_json, is_active, updated_by, updated_at)
        VALUES (%s, %s, TRUE, %s, NOW())
        RETURNING id, name, layout_json, is_active, updated_by, updated_at;
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(select_sql)
                existing = cur.fetchone()
                if existing:
                    cur.execute(
                        update_sql,
                        (clean_name, Jsonb(normalized_layout), updated_by, int(existing["id"])),
                    )
                else:
                    cur.execute(
                        insert_sql,
                        (clean_name, Jsonb(normalized_layout), updated_by),
                    )
                row = cur.fetchone()
                assert row is not None
                out = dict(row)
                out["layout_json"] = self._normalize_floorplan_layout(out.get("layout_json"))
                return out




