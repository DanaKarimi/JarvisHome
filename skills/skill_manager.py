from datetime import datetime
from typing import Any
from core.logger import jarvis_logger
from memory.database import DatabaseManager


class SkillManager:
    """
    Per-User Skill Library with 3 Strict Anti-Bloat Rules:
    1. Priority / 3-Repeat Gate: A newly generated script starts as `candidate` (usage_count=1).
       It is ONLY promoted to a permanent `active` skill when `usage_count >= 3` OR `is_priority=True`.
    2. 30-Day Auto-Pruning: `prune_stale_skills(days=30)` automatically archives any `active` skill
       whose `last_used_at` is older than `days` days.
    3. Strict User Isolation: `get_active_skills(user_id)` returns ONLY that user's active skills.
    """

    PROMOTION_THRESHOLD = 3

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.db = db_manager or DatabaseManager()

    def record_skill_usage(
        self,
        user_id: int,
        name: str,
        code: str,
        description: str = "",
        is_priority: bool = False,
    ) -> dict[str, Any]:
        """
        Records or increments a user skill's usage.
        - Starts as `candidate` (`usage_count = 1`) unless `is_priority=True`.
        - Automatically promotes to `active` when `usage_count >= 3` or `is_priority=True`.
        """
        uid = self.db._require_user_id(user_id)
        initial_status = "active" if is_priority else "candidate"

        sql = """
        INSERT INTO user_skills (
            user_id, name, description, code, usage_count, is_priority, status, last_used_at
        )
        VALUES (%s, %s, %s, %s, 1, %s, %s, NOW())
        ON CONFLICT (user_id, name) DO UPDATE
        SET description = EXCLUDED.description,
            code = EXCLUDED.code,
            usage_count = user_skills.usage_count + 1,
            is_priority = user_skills.is_priority OR EXCLUDED.is_priority,
            status = CASE
                WHEN (user_skills.usage_count + 1) >= %s
                     OR user_skills.is_priority
                     OR EXCLUDED.is_priority
                THEN 'active'
                ELSE 'candidate'
            END,
            last_used_at = NOW()
        RETURNING id, user_id, name, description, code, usage_count, is_priority, status, last_used_at, created_at;
        """
        with self.db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        uid,
                        name,
                        description,
                        code,
                        bool(is_priority),
                        initial_status,
                        self.PROMOTION_THRESHOLD,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                skill = dict(row)
                jarvis_logger.bind(
                    user_id=uid,
                    skill_name=name,
                    usage_count=skill["usage_count"],
                    status=skill["status"],
                ).info("Recorded skill usage in Per-User Skill Library")
                return skill

    def get_active_skills(self, user_id: int) -> list[dict[str, Any]]:
        """Returns ONLY active skills belonging to `user_id`."""
        uid = self.db._require_user_id(user_id)
        sql = """
        SELECT id, user_id, name, description, code, usage_count, is_priority, status, last_used_at, created_at
        FROM user_skills
        WHERE user_id = %s AND status = 'active'
        ORDER BY usage_count DESC, last_used_at DESC;
        """
        with self.db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid,))
                return [dict(r) for r in cur.fetchall()]

    def get_skill(self, user_id: int, name: str) -> dict[str, Any] | None:
        uid = self.db._require_user_id(user_id)
        sql = """
        SELECT id, user_id, name, description, code, usage_count, is_priority, status, last_used_at, created_at
        FROM user_skills
        WHERE user_id = %s AND name = %s;
        """
        with self.db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (uid, name))
                row = cur.fetchone()
                return dict(row) if row else None

    def set_last_used_at(self, user_id: int, name: str, last_used_at: datetime) -> dict[str, Any] | None:
        """Helper to update `last_used_at` (used for testing 30-day staleness pruning)."""
        uid = self.db._require_user_id(user_id)
        sql = """
        UPDATE user_skills
        SET last_used_at = %s
        WHERE user_id = %s AND name = %s
        RETURNING id, user_id, name, description, code, usage_count, is_priority, status, last_used_at, created_at;
        """
        with self.db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (last_used_at, uid, name))
                row = cur.fetchone()
                return dict(row) if row else None

    def prune_stale_skills(self, days: int = 30, user_id: int | None = None) -> list[dict[str, Any]]:
        """
        Automatically archives any `active` skill whose `last_used_at` is older than `days` days.
        If `user_id` is provided, prunes only for that user; otherwise prunes across the table.
        """
        with self.db.get_connection() as conn:
            with conn.cursor() as cur:
                if user_id is not None:
                    uid = self.db._require_user_id(user_id)
                    sql = """
                    UPDATE user_skills
                    SET status = 'archived'
                    WHERE user_id = %s
                      AND status = 'active'
                      AND last_used_at < (NOW() - (%s * INTERVAL '1 day'))
                    RETURNING id, user_id, name, status, last_used_at;
                    """
                    cur.execute(sql, (uid, int(days)))
                else:
                    sql = """
                    UPDATE user_skills
                    SET status = 'archived'
                    WHERE status = 'active'
                      AND last_used_at < (NOW() - (%s * INTERVAL '1 day'))
                    RETURNING id, user_id, name, status, last_used_at;
                    """
                    cur.execute(sql, (int(days),))
                pruned = [dict(r) for r in cur.fetchall()]
                jarvis_logger.bind(pruned_count=len(pruned), days=days).info(
                    "Executed 30-day auto-pruning on stale active skills"
                )
                return pruned
