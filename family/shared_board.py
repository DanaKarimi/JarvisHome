from datetime import datetime, timezone
from typing import Any
from core.logger import jarvis_logger
from memory.database import DatabaseManager


class SharedFamilyBoard:
    """
    Shared Family Board (`family_board_items`):
    Manages shared household events (e.g., guests coming over), shared shopping lists,
    announcements, and member presence status.
    Readable and writable by all family members while keeping private memories/tasks 100% isolated.
    """

    VALID_ITEM_TYPES = {"event", "shopping", "announcement", "presence"}
    VALID_STATUSES = {"active", "completed", "cancelled"}

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.db = db_manager or DatabaseManager()

    @classmethod
    def _validate_item_type(cls, item_type: str) -> str:
        it = item_type.strip().lower()
        if it not in cls.VALID_ITEM_TYPES:
            raise ValueError(f"Invalid item_type '{item_type}'. Expected one of {sorted(cls.VALID_ITEM_TYPES)}")
        return it

    @classmethod
    def _validate_status(cls, status: str) -> str:
        st = status.strip().lower()
        if st not in cls.VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Expected one of {sorted(cls.VALID_STATUSES)}")
        return st

    def add_item(
        self,
        user_id: int,
        item_type: str,
        title: str,
        details: dict[str, Any] | None = None,
        event_at: datetime | str | None = None,
    ) -> dict[str, Any]:
        it = self._validate_item_type(item_type)
        parsed_event_at: datetime | None = None
        if isinstance(event_at, str):
            parsed_event_at = datetime.fromisoformat(event_at)
            if parsed_event_at.tzinfo is None:
                parsed_event_at = parsed_event_at.replace(tzinfo=timezone.utc)
        elif isinstance(event_at, datetime):
            parsed_event_at = event_at if event_at.tzinfo else event_at.replace(tzinfo=timezone.utc)

        return self.db.create_family_board_item(
            created_by_user_id=user_id,
            item_type=it,
            title=title,
            details=details or {},
            event_at=parsed_event_at,
            status="active",
        )

    def list_items(
        self,
        item_type: str | None = None,
        status: str | None = "active",
    ) -> list[dict[str, Any]]:
        it = self._validate_item_type(item_type) if item_type is not None else None
        st = self._validate_status(status) if status is not None else None
        return self.db.get_family_board_items(item_type=it, status=st)

    def get_upcoming_events(self) -> list[dict[str, Any]]:
        """Returns all active shared household events."""
        return self.db.get_family_board_items(item_type="event", status="active")

    def update_status(
        self,
        user_id: int,
        item_id: int,
        status: str = "completed",
    ) -> dict[str, Any] | None:
        st = self._validate_status(status)
        updated = self.db.update_family_board_item_status(
            user_id=user_id,
            item_id=item_id,
            status=st,
        )
        jarvis_logger.bind(user_id=user_id, item_id=item_id, status=st).info(
            "SharedFamilyBoard item status updated"
        )
        return updated

    def complete_item(self, user_id: int, item_id: int) -> dict[str, Any] | None:
        return self.update_status(user_id=user_id, item_id=item_id, status="completed")
