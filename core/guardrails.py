from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import re
from typing import Any
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from memory.database import DatabaseManager


class SafetyLevel(str, Enum):
    GREEN = "GREEN"
    RED = "RED"


@dataclass
class ApprovalRequest:
    id: int
    user_id: int
    action: str
    reason: str
    status: str = "pending"
    created_at: datetime | None = None


@dataclass
class ApprovalRequiredResponse:
    requires_approval: bool
    safety_level: SafetyLevel
    approval_request: ApprovalRequest
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "requires_approval": self.requires_approval,
            "safety_level": self.safety_level.value,
            "approval_id": self.approval_request.id,
            "user_id": self.approval_request.user_id,
            "action": self.approval_request.action,
            "reason": self.approval_request.reason,
            "status": self.approval_request.status,
            "message": self.message,
        }


class GuardrailManager:
    """
    Classifies actions into GREEN (Auto-Execute) or RED (Approval Required).
    When a RED action is detected, it does NOT execute it; instead it persists a pending
    ApprovalRequest in PostgreSQL (`approval_requests` table) and returns an ApprovalRequiredResponse.
    """

    RED_COMMAND_PATTERNS: list[tuple[re.Pattern, str]] = [
        (re.compile(r"\bsudo\b", re.IGNORECASE), "Privileged 'sudo' command requires explicit approval"),
        (re.compile(r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\b|--recursive|--force)", re.IGNORECASE), "Destructive recursive/forced deletion requires approval"),
        (re.compile(r"\b(chmod|chown|chgrp)\b", re.IGNORECASE), "Permission/ownership modification requires approval"),
        (re.compile(r"\b(shutdown|reboot|poweroff|halt)\b", re.IGNORECASE), "System power state command requires approval"),
        (re.compile(r"\b(systemctl|service)\b", re.IGNORECASE), "System service management requires approval"),
        (re.compile(r"\b(mkfs|fdisk|dd|mount|umount)\b", re.IGNORECASE), "Low-level disk/filesystem command requires approval"),
        (re.compile(r"\b(curl|wget|ssh|scp|nc|netcat|telnet)\b", re.IGNORECASE), "Outbound network/remote transfer requires approval"),
        (re.compile(r"\b(kill|pkill|killall)\b", re.IGNORECASE), "Process termination command requires approval"),
        (re.compile(r"(^|[\s;|&])/(etc|root|boot|var|usr|bin|sbin|proc|sys)(/|$)", re.IGNORECASE), "Accessing system root path outside user workspace requires approval"),
        (re.compile(r"\.\./", re.IGNORECASE), "Parent path traversal '../' outside user workspace requires approval"),
    ]

    def __init__(self, db_manager: DatabaseManager | None = None):
        self.db = db_manager or DatabaseManager()

    def classify_action(
        self,
        user_id: int,
        action_type: str,
        command: str | None = None,
        target_path: str | None = None,
        outbound_network: bool = False,
    ) -> tuple[SafetyLevel, str]:
        """
        Determines whether an action is GREEN or RED and returns (SafetyLevel, reason).
        """
        if outbound_network or action_type.lower() in {"outbound_network", "external_message", "system_destructive"}:
            return SafetyLevel.RED, f"Action type '{action_type}' involves external network or destructive OS impact."

        # Check target_path against user's isolated workspace
        if target_path is not None:
            ws = UserWorkspace(user_id=user_id)
            try:
                resolved = ws.resolve_path(target_path)
            except PermissionError as exc:
                return SafetyLevel.RED, f"Path escape outside user workspace: {exc}"

            if action_type.lower() in {"delete_file", "delete"}:
                name_lower = resolved.name.lower()
                is_temp = (
                    name_lower.startswith("tmp")
                    or name_lower.startswith("temp")
                    or name_lower.endswith(".tmp")
                    or name_lower.endswith(".temp")
                    or "tmp" in resolved.parts
                )
                if not is_temp:
                    return SafetyLevel.RED, f"Deleting non-temp file '{target_path}' requires approval."

        # Check shell/command strings
        if command:
            for pattern, reason in self.RED_COMMAND_PATTERNS:
                if pattern.search(command):
                    return SafetyLevel.RED, reason

        return SafetyLevel.GREEN, "Safe workspace-scoped or read-only action."

    def create_pending_approval(self, user_id: int, action: str, reason: str) -> ApprovalRequiredResponse:
        """Persists a pending ApprovalRequest in PostgreSQL and returns ApprovalRequiredResponse."""
        row = self.db.create_approval_request(
            user_id=user_id,
            action=action,
            reason=reason,
            status="pending",
        )
        req = ApprovalRequest(
            id=row["id"],
            user_id=row["user_id"],
            action=row["action"],
            reason=row["reason"],
            status=row["status"],
            created_at=row.get("created_at"),
        )
        jarvis_logger.bind(
            user_id=user_id,
            approval_id=req.id,
            action=action,
            reason=reason,
        ).warning("RED GUARDRAIL TRIGGERED: Action blocked pending user approval")
        return ApprovalRequiredResponse(
            requires_approval=True,
            safety_level=SafetyLevel.RED,
            approval_request=req,
            message=f"RED Guardrail: Action '{action}' blocked. Pending approval #{req.id} ({reason}).",
        )

    def check_or_request_approval(
        self,
        user_id: int,
        action_type: str,
        action_summary: str,
        command: str | None = None,
        target_path: str | None = None,
        outbound_network: bool = False,
    ) -> ApprovalRequiredResponse | None:
        """
        Returns None if the action is GREEN (safe to execute immediately),
        or an ApprovalRequiredResponse (with DB record created) if RED.
        """
        level, reason = self.classify_action(
            user_id=user_id,
            action_type=action_type,
            command=command,
            target_path=target_path,
            outbound_network=outbound_network,
        )
        if level == SafetyLevel.RED:
            return self.create_pending_approval(user_id=user_id, action=action_summary, reason=reason)
        jarvis_logger.bind(user_id=user_id, action=action_summary).debug("GREEN GUARDRAIL: Auto-approved")
        return None
