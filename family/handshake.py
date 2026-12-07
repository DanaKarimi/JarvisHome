from datetime import datetime, timezone
from typing import Any
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from memory.database import DatabaseManager
from proactive.governor import AntiSpamGovernor


class AgentHandshakeManager:
    """
    Inter-Agent Family Protocol (`Agent_Handshake`):
    Enables controlled coordination between family members' agent instances with ZERO
    cross-access to private memories, tasks, or workspaces.
    - Formats incoming coordination requests in the recipient's (`to_user_id`) persona.
    - Respects the recipient's DND/Focus state via `AntiSpamGovernor`.
    - Strictly enforces `responder_user_id == handshake.to_user_id` before allowing an answer.
    - Formats ONLY the explicit `reply_text` in the sender's (`from_user_id`) persona.
    """

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        governor: AntiSpamGovernor | None = None,
        trace_manager: ThoughtTraceManager | None = None,
    ):
        self.db = db_manager or DatabaseManager()
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.db)
        self.governor = governor or AntiSpamGovernor(
            db_manager=self.db,
            trace_manager=self.traces,
        )

    @staticmethod
    def _format_in_persona(
        recipient_user: dict[str, Any],
        sender_display_name: str,
        header: str,
        body: str,
    ) -> str:
        persona = recipient_user.get("persona") or {}
        tone = persona.get("tone", "polite and clear")
        style = persona.get("style", "conversational")
        rules = persona.get("motivation_rules") or []
        rule_note = f" | Persona Rule: {rules[0]}" if rules else ""

        return (
            f"[To: {recipient_user['display_name']} | Tone: {tone} | Style: {style}{rule_note}] "
            f"{header} from {sender_display_name}: \"{body}\""
        )

    def initiate_handshake(
        self,
        from_user_id: int,
        to_user_id: int,
        intent: str,
        message: str,
        priority: str = "normal",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Initiates an inter-agent handshake from `from_user_id` to `to_user_id`.
        Loads ONLY `to_user_id`'s user profile (display_name & persona) — NEVER reads
        `to_user_id`'s private tasks, semantic_memories, or workspace.
        """
        from_uid = self.db._require_user_id(from_user_id)
        to_uid = self.db._require_user_id(to_user_id)
        if from_uid == to_uid:
            raise ValueError("Cannot initiate an inter-agent handshake with the same user_id.")

        sender = self.db.get_user(from_uid)
        recipient = self.db.get_user(to_uid)
        if not sender:
            raise ValueError(f"Sender user_id={from_uid} does not exist.")
        if not recipient:
            raise ValueError(f"Recipient user_id={to_uid} does not exist.")

        delivered_prompt = self._format_in_persona(
            recipient_user=recipient,
            sender_display_name=sender["display_name"],
            header=f"Family Handshake Request ({intent})",
            body=message,
        )

        # Record ThoughtTrace for sender
        sender_trace = self.traces.record_trace(
            user_id=from_uid,
            trigger_type="agent_handshake_initiated",
            inputs_considered={
                "from_user_id": from_uid,
                "to_user_id": to_uid,
                "recipient_display_name": recipient["display_name"],
                "recipient_persona_tone": (recipient.get("persona") or {}).get("tone"),
                "intent": intent,
                "private_data_accessed": False,
            },
            reasoning_steps=[
                f"Validated sender ({sender['display_name']}) and recipient ({recipient['display_name']}).",
                f"Adapted request message into recipient's persona tone ('{(recipient.get('persona') or {}).get('tone')}').",
                "Verified zero access to recipient's private tasks, semantic memories, or workspace.",
                "Routed formatted prompt through AntiSpamGovernor respecting recipient's DND settings.",
            ],
            final_decision=f"Initiated handshake to user_id={to_uid} for intent='{intent}'.",
        )

        delivery_record = self.governor.evaluate_and_send(
            user_id=to_uid,
            content=delivered_prompt,
            priority=priority,
            trace_id=None,
            now=now,
        )

        handshake_status = "delivered" if delivery_record["status"] == "delivered" else "pending"
        handshake = self.db.create_agent_handshake(
            from_user_id=from_uid,
            to_user_id=to_uid,
            intent=intent,
            raw_request=message,
            delivered_prompt=delivered_prompt,
            status=handshake_status,
        )

        jarvis_logger.bind(
            handshake_id=handshake["id"],
            from_user_id=from_uid,
            to_user_id=to_uid,
            delivery_status=delivery_record["status"],
        ).info("Initiated inter-agent handshake")

        return {
            "handshake": handshake,
            "delivery": delivery_record,
            "trace": sender_trace,
        }

    def respond_to_handshake(
        self,
        handshake_id: int,
        responder_user_id: int,
        reply_text: str,
        priority: str = "normal",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Records `responder_user_id`'s explicit answer to `handshake_id` and delivers
        the formatted reply back to `from_user_id`.
        Strictly enforces `responder_user_id == handshake.to_user_id` (raises PermissionError otherwise).
        """
        resp_uid = self.db._require_user_id(responder_user_id)
        existing = self.db.get_agent_handshake(handshake_id=handshake_id)
        if not existing:
            raise ValueError(f"Handshake #{handshake_id} does not exist.")

        if existing["to_user_id"] != resp_uid:
            jarvis_logger.bind(
                handshake_id=handshake_id,
                expected_to_user_id=existing["to_user_id"],
                attempted_by_user_id=resp_uid,
            ).warning("Blocked unauthorized attempt to respond to another user's handshake")
            raise PermissionError(
                f"Access denied: User {resp_uid} is not the authorized recipient of handshake #{handshake_id}."
            )

        sender = self.db.get_user(existing["from_user_id"])
        responder = self.db.get_user(resp_uid)
        assert sender is not None and responder is not None

        updated = self.db.update_agent_handshake_response(
            handshake_id=handshake_id,
            responder_user_id=resp_uid,
            response_text=reply_text,
            status="answered",
        )
        assert updated is not None

        formatted_reply = self._format_in_persona(
            recipient_user=sender,
            sender_display_name=responder["display_name"],
            header=f"Family Handshake Reply ({existing['intent']})",
            body=reply_text,
        )

        reply_trace = self.traces.record_trace(
            user_id=resp_uid,
            trigger_type="agent_handshake_responded",
            inputs_considered={
                "handshake_id": handshake_id,
                "from_user_id": existing["from_user_id"],
                "responder_user_id": resp_uid,
                "intent": existing["intent"],
                "private_data_shared": False,
            },
            reasoning_steps=[
                f"Verified user_id={resp_uid} is the designated recipient of handshake #{handshake_id}.",
                "Packaged ONLY the explicit user-approved reply_text without attaching any private memories or tasks.",
                f"Formatted reply into requester {sender['display_name']}'s persona tone ('{(sender.get('persona') or {}).get('tone')}').",
            ],
            final_decision=f"Answered handshake #{handshake_id} and dispatched reply to user_id={existing['from_user_id']}.",
        )

        reply_delivery = self.governor.evaluate_and_send(
            user_id=existing["from_user_id"],
            content=formatted_reply,
            priority=priority,
            trace_id=None,
            now=now,
        )

        return {
            "handshake": updated,
            "formatted_reply": formatted_reply,
            "reply_delivery": reply_delivery,
            "trace": reply_trace,
        }

    def get_handshakes_for_user(
        self,
        user_id: int,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Returns ONLY handshakes where `user_id` is either `from_user_id` or `to_user_id`.
        Third-party users never see handshakes between other family members.
        """
        return self.db.get_agent_handshakes_for_user(user_id=user_id, status=status)
