import time
from collections import OrderedDict
from threading import RLock
from typing import Any
from config.settings import settings
from core.logger import jarvis_logger


class WorkingMemory:
    """
    Layer 1: Fast in-RAM working memory cache strictly scoped per user_id
    for active context, today's focus, and recent state.
    """

    def __init__(
        self,
        max_users: int = settings.RAM_CACHE_MAX_USERS,
        max_items_per_user: int = settings.RAM_CACHE_MAX_ITEMS_PER_USER,
        ttl_seconds: int = settings.RAM_CACHE_TTL_SECONDS,
    ):
        self.max_users = max_users
        self.max_items_per_user = max_items_per_user
        self.ttl_seconds = ttl_seconds
        self._lock = RLock()
        # {user_id: OrderedDict[key, (value, timestamp)]}
        self._store: OrderedDict[int, OrderedDict[str, tuple[Any, float]]] = OrderedDict()

    @staticmethod
    def _validate_user_id(user_id: int) -> int:
        if user_id is None or not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            raise ValueError(f"Valid positive integer user_id is required, got: {user_id!r}")
        return user_id

    def _get_user_bucket(self, user_id: int, create: bool = False) -> OrderedDict[str, tuple[Any, float]] | None:
        uid = self._validate_user_id(user_id)
        if uid in self._store:
            self._store.move_to_end(uid)
            return self._store[uid]
        if not create:
            return None
        if len(self._store) >= self.max_users:
            evicted_uid, _ = self._store.popitem(last=False)
            jarvis_logger.bind(evicted_user_id=evicted_uid).debug("Evicted oldest user bucket from WorkingMemory")
        self._store[uid] = OrderedDict()
        return self._store[uid]

    def set(self, user_id: int, key: str, value: Any) -> None:
        """Sets a key-value pair in the user's working memory."""
        with self._lock:
            bucket = self._get_user_bucket(user_id, create=True)
            assert bucket is not None
            if key in bucket:
                bucket.move_to_end(key)
            elif len(bucket) >= self.max_items_per_user:
                bucket.popitem(last=False)
            bucket[key] = (value, time.time())
            jarvis_logger.bind(user_id=user_id, key=key).debug("Updated Layer 1 working memory")

    def get(self, user_id: int, key: str, default: Any = None) -> Any:
        """Retrieves a value for a given key from the user's working memory."""
        with self._lock:
            bucket = self._get_user_bucket(user_id, create=False)
            if not bucket or key not in bucket:
                return default
            value, ts = bucket[key]
            if time.time() - ts > self.ttl_seconds:
                del bucket[key]
                return default
            bucket.move_to_end(key)
            return value

    def set_active_state(
        self,
        user_id: int,
        active_context: str | None = None,
        todays_focus: str | None = None,
        recent_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Helper to update structured active context, today's focus, and recent state for a user."""
        with self._lock:
            if active_context is not None:
                self.set(user_id, "active_context", active_context)
            if todays_focus is not None:
                self.set(user_id, "todays_focus", todays_focus)
            if recent_state is not None:
                self.set(user_id, "recent_state", recent_state)
            return self.get_active_state(user_id)

    def get_active_state(self, user_id: int) -> dict[str, Any]:
        """Returns the user's active context, today's focus, and recent state."""
        with self._lock:
            self._validate_user_id(user_id)
            return {
                "active_context": self.get(user_id, "active_context"),
                "todays_focus": self.get(user_id, "todays_focus"),
                "recent_state": self.get(user_id, "recent_state", default={}),
            }

    def get_all(self, user_id: int) -> dict[str, Any]:
        """Returns all non-expired key-value pairs for the specified user_id."""
        with self._lock:
            bucket = self._get_user_bucket(user_id, create=False)
            if not bucket:
                return {}
            now = time.time()
            expired_keys = [k for k, (_, ts) in bucket.items() if now - ts > self.ttl_seconds]
            for k in expired_keys:
                del bucket[k]
            return {k: v for k, (v, _) in bucket.items()}

    def delete(self, user_id: int, key: str) -> bool:
        with self._lock:
            bucket = self._get_user_bucket(user_id, create=False)
            if bucket and key in bucket:
                del bucket[key]
                return True
            return False

    def clear_user(self, user_id: int) -> None:
        with self._lock:
            uid = self._validate_user_id(user_id)
            self._store.pop(uid, None)
