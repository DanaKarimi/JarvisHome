import json
from pathlib import Path
from typing import Any
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from adapters.base import BaseAdapter
from config.settings import settings
from core.logger import jarvis_logger
from core.orchestrator import JarvisOrchestrator, OrchestratorResponse


class TelegramAdapter(BaseAdapter):
    """
    Telegram Bot Channel Bridge using `python-telegram-bot`:
    - Maps incoming `telegram_id` to the user's isolated Jarvis `user_id` (rejects unauthorized users).
    - Handles text, voice messages, photos, and PDF documents by delegating to `JarvisOrchestrator`.
    - Builds a Telegram `InlineKeyboardMarkup` with `✅ Approve` (`approve:<id>`) and `❌ Reject` (`reject:<id>`)
      callback buttons whenever a RED-light `approval_request` is triggered.
    - Resolves callbacks via `handle_approval_callback(telegram_id, callback_data)` with strict ownership security.
    """

    channel_name = "telegram"

    def __init__(self, orchestrator: JarvisOrchestrator | None = None):
        super().__init__(orchestrator=orchestrator)

    def resolve_user_id(self, telegram_id: int) -> int:
        """
        Maps a Telegram user/chat ID to a Jarvis `user_id`:
        1. Looks up `users.telegram_id` in PostgreSQL.
        2. Fallback: checks `settings.TELEGRAM_ALLOWED_MAP` (`{"<telegram_id>": "<username>"}`)
           and links `telegram_id` if the username exists.
        Raises PermissionError if unauthorized.
        """
        tid = int(telegram_id)
        user = self.orchestrator.memory.get_user_by_telegram_id(tid)
        if user:
            return int(user["id"])

        try:
            allowed_map = json.loads(settings.TELEGRAM_ALLOWED_MAP or "{}")
        except json.JSONDecodeError:
            allowed_map = {}

        mapped_username = allowed_map.get(str(tid))
        if mapped_username:
            by_name = self.orchestrator.memory.get_user_by_username(mapped_username)
            if by_name:
                self.orchestrator.memory.db.set_user_telegram_id(by_name["id"], tid)
                return int(by_name["id"])

        jarvis_logger.bind(telegram_id=tid).warning("Rejected unauthorized Telegram user")
        raise PermissionError(f"Unauthorized Telegram ID: {tid} is not mapped to any Jarvis user.")

    @staticmethod
    def build_approval_keyboard(approval_id: int) -> InlineKeyboardMarkup:
        """Builds an InlineKeyboardMarkup with `approve:<id>` and `reject:<id>` buttons."""
        buttons = [
            [
                InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{approval_id}"),
                InlineKeyboardButton(text="❌ Reject", callback_data=f"reject:{approval_id}"),
            ]
        ]
        return InlineKeyboardMarkup(buttons)

    def render_response(self, response: OrchestratorResponse) -> dict[str, Any]:
        reply_markup: InlineKeyboardMarkup | None = None
        inline_buttons: list[dict[str, str]] = []

        if response.requires_approval and response.approval_request is not None:
            aid = response.approval_request.id
            reply_markup = self.build_approval_keyboard(aid)
            inline_buttons = [
                {"text": "✅ Approve", "callback_data": f"approve:{aid}"},
                {"text": "❌ Reject", "callback_data": f"reject:{aid}"},
            ]

        return {
            "user_id": response.user_id,
            "channel": self.channel_name,
            "text": response.text,
            "tier": response.tier,
            "requires_approval": response.requires_approval,
            "approval_id": response.approval_request.id if response.approval_request else None,
            "reply_markup": reply_markup,
            "inline_buttons": inline_buttons,
            "voice_reply_path": response.voice_reply_path,
            "response": response,
        }

    def send_message(
        self,
        user_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        request_voice_reply: bool = False,
    ) -> dict[str, Any]:
        resp = self.orchestrator.handle_message(
            user_id=user_id,
            text=text,
            attachments=attachments,
            channel=self.channel_name,
            request_voice_reply=request_voice_reply,
        )
        return self.render_response(resp)

    def handle_telegram_message(
        self,
        telegram_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        request_voice_reply: bool = False,
    ) -> dict[str, Any]:
        """Entry point taking a raw `telegram_id`, resolving it to `user_id`, and processing."""
        uid = self.resolve_user_id(telegram_id=telegram_id)
        return self.send_message(
            user_id=uid,
            text=text,
            attachments=attachments,
            request_voice_reply=request_voice_reply,
        )

    def handle_approval_callback(self, telegram_id: int, callback_data: str) -> dict[str, Any]:
        """
        Handles Telegram inline keyboard callbacks (`approve:<id>` or `reject:<id>`).
        Strictly enforces that `telegram_id` maps to a valid `user_id` AND that `user_id`
        owns the `ApprovalRequest` (raises PermissionError otherwise).
        """
        uid = self.resolve_user_id(telegram_id=telegram_id)
        if ":" not in callback_data:
            raise ValueError(f"Invalid approval callback_data: {callback_data!r}")

        action_str, id_str = callback_data.strip().split(":", 1)
        action_lower = action_str.lower()
        if action_lower not in {"approve", "reject"} or not id_str.isdigit():
            raise ValueError(f"Invalid approval callback_data: {callback_data!r}")

        approval_id = int(id_str)
        approved = action_lower == "approve"
        return self.orchestrator.resolve_approval(
            user_id=uid,
            approval_id=approval_id,
            approved=approved,
        )
