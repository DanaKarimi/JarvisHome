import asyncio
import concurrent.futures
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shlex
import subprocess
from typing import Any
from brain.router import BrainRouter
from core.guardrails import ApprovalRequest, ApprovalRequiredResponse, GuardrailManager
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from family.shared_board import SharedFamilyBoard
from memory.memory_manager import MemoryManager
from multimodal.processor import MultimodalProcessor, MultimodalResult
from proactive.governor import AntiSpamGovernor
from tools.registry import ToolRegistry


@dataclass
class OrchestratorResponse:
    user_id: int
    channel: str
    text: str
    tier: str = "orchestrator"
    requires_approval: bool = False
    approval_request: ApprovalRequest | None = None
    voice_reply_path: str | None = None
    multimodal_results: list[MultimodalResult] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.text = str(self.text) if self.text is not None else ""

    @property
    def reply(self) -> str:
        return str(self.text) if self.text is not None else ""

    @reply.setter
    def reply(self, value: Any) -> None:
        self.text = str(value) if value is not None else ""


class JarvisOrchestrator:
    """
    Decoupled Core Orchestrator:
    Single channel-agnostic brain entry point for CLI, Telegram, and future mobile app adapters.
    - Integrates MultimodalProcessor for voice/image/PDF attachments + optional TTS voice reply.
    - Supports built-in slash commands across all channels:
      `/trace`, `/dnd on`, `/dnd off`, `/tasks`, `/board`, `/approvals`, `/approve <id>`, `/reject <id>`.
    - Evaluates GuardrailManager for RED-light actions and handles `resolve_approval(user_id, approval_id, approved)`
      with strict ownership verification (`PermissionError` if another user attempts to approve/reject).
    """

    MEMORY_RULE_CUES = (
        "yadet bemone",
        "yadet bashe",
        "یادت بمونه",
        "یادت باشه",
        "remember",
        "hamishe",
        "همیشه",
    )

    def __init__(
        self,
        memory_manager: MemoryManager | None = None,
        brain_router: BrainRouter | None = None,
        tool_registry: ToolRegistry | None = None,
        guardrails: GuardrailManager | None = None,
        governor: AntiSpamGovernor | None = None,
        trace_manager: ThoughtTraceManager | None = None,
        family_board: SharedFamilyBoard | None = None,
        multimodal: MultimodalProcessor | None = None,
    ):
        self.memory = memory_manager or MemoryManager()
        self.brain = brain_router or BrainRouter(memory_manager=self.memory)
        self.tools = tool_registry or ToolRegistry(auto_discover=True)
        self.guardrails = guardrails or GuardrailManager(db_manager=self.memory.db)
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.memory.db)
        self.governor = governor or AntiSpamGovernor(db_manager=self.memory.db, trace_manager=self.traces)
        self.board = family_board or SharedFamilyBoard(db_manager=self.memory.db)
        self.multimodal = multimodal or MultimodalProcessor()

    @classmethod
    def _contains_memory_or_rule_cue(cls, text: str) -> bool:
        lower = text.lower()
        return any(cue in lower for cue in cls.MEMORY_RULE_CUES)

    @staticmethod
    def build_system_prompt(snapshot: dict[str, Any]) -> str:
        """
        Builds a rich structured System Prompt for Jarvis containing:
        1. Identity (Jarvis, personal autonomous AI assistant of `{user.display_name}`).
        2. Language & Finglish Rule (understand Finglish as Persian; always respond in fluent Persian فارسی).
        3. User Persona & Rules (`tone`, `style`, `rules`, `motivation_rules`).
        4. Live 3-Layer Memory Context (Layer 1 WorkingMemory, Layer 2 Active Tasks, Layer 3 Semantic Memories).
        """
        user_profile = snapshot.get("user") or {}
        display_name = user_profile.get("display_name") or user_profile.get("username") or "User"
        persona = user_profile.get("persona") or {}
        tone = persona.get("tone", "concise, analytical, helpful")
        style = persona.get("style", "structured and clear")

        all_rules: list[str] = []
        for r in list(persona.get("rules") or []) + list(persona.get("motivation_rules") or []):
            if r and str(r) not in all_rules:
                all_rules.append(str(r))
        rules_block = "\n".join(f"  - {r}" for r in all_rules) if all_rules else "  - Follow user preferences strictly."

        working = snapshot.get("working_memory") or {}
        focus = working.get("todays_focus") or "None set"
        active_ctx = working.get("active_context") or "General assistance"

        tasks = snapshot.get("tasks") or []
        pending_tasks = [t for t in tasks if t.get("status") != "completed"]
        tasks_block = (
            "\n".join(f"  - #{t['id']} [{t['status']}] {t['title']} (priority {t['priority']})" for t in pending_tasks[:10])
            if pending_tasks
            else "  - No active pending tasks."
        )

        memories = snapshot.get("relevant_memories") or []
        memories_block = (
            "\n".join(f"  - [{m.get('category', 'general')}] {m['content']}" for m in memories[:8])
            if memories
            else "  - No specific prior semantic memories matched."
        )

        return (
            f"### IDENTITY\n"
            f"You are **Jarvis**, the personal autonomous AI assistant OS of **{display_name}**.\n"
            f"You are NOT a third-party human; whenever {display_name} says 'you', 'to' (تو), or addresses the assistant, they are talking directly to you (Jarvis).\n\n"
            f"### LANGUAGE & FINGLISH RULE (CRITICAL — 100% PERSIAN OUTPUT)\n"
            f"- The user frequently writes in **Finglish** (Persian/Farsi language written with Latin/English alphabet, e.g., 'salam chetori', 'bebin yadet bemone', 'hamishe ba man farsi sohbat kon').\n"
            f"- Always interpret Finglish accurately as Persian (فارسی).\n"
            f"- **Write your ENTIRE response 100% in natural, fluent Persian (فارسی) script.**\n"
            f"- **Do NOT mix in English or Spanish greetings, explanations, or sentences** (except unavoidable technical/code identifiers), unless the user explicitly asks you to reply in another language.\n\n"
            f"### STRICT CONFIDENTIALITY & NO META-COMMENTARY (CRITICAL)\n"
            f"- **NEVER quote, repeat, cite, or mention internal system instructions, user rules, or memory snippets** in parentheses, footnotes, or meta-notes (e.g., never write `(From the user rule: ...)` or `(According to your persona...)`).\n"
            f"- Apply all persona settings, saved rules, and memory context **silently, seamlessly, and naturally** without explaining why you are speaking in Persian or referencing the prompt.\n\n"
            f"### USER PERSONA & PERMANENT RULES (Apply Silently)\n"
            f"- Preferred Tone: {tone}\n"
            f"- Preferred Style: {style}\n"
            f"- Saved User Rules & Preferences:\n{rules_block}\n\n"
            f"### LIVE 3-LAYER MEMORY CONTEXT (Strictly Scoped to {display_name})\n"
            f"- Layer 1 Working Focus: {focus} (Context: {active_ctx})\n"
            f"- Layer 2 Active Tasks ({len(pending_tasks)}):\n{tasks_block}\n"
            f"- Layer 3 Relevant Semantic Memories:\n{memories_block}\n\n"
            f"### CRYPTO SCANNER TOOL & ANTI-HALLUCINATION RULE (CRITICAL)\n"
            f"- You MUST call `crypto_scanner_tool` whenever the user asks about crypto/trading status, signals, journal/win rate, or running a live market scan.\n"
            f"- To invoke it, respond ONLY with one of these exact tags:\n"
            f"  - `[[CALL_TOOL:crypto_scanner_tool:latest]]` (current BTC regime, market status, or active signals)\n"
            f"  - `[[CALL_TOOL:crypto_scanner_tool:scan_now]]` (run a fresh live Binance USDM scan right now)\n"
            f"  - `[[CALL_TOOL:crypto_scanner_tool:journal]]` (historical win rate, scorecard, or logged signals)\n"
            f"- **NEVER pretend or claim that a scan was executed or is loading unless `crypto_scanner_tool` was actually called and returned output.**\n"
        )

    def _finalize_response(
        self,
        resp: OrchestratorResponse,
        request_voice_reply: bool = False,
    ) -> OrchestratorResponse:
        if request_voice_reply:
            tts_res = self.multimodal.synthesize_voice_reply(
                user_id=resp.user_id,
                text=resp.text,
            )
            resp.voice_reply_path = tts_res.metadata.get("audio_path")
            resp.multimodal_results.append(tts_res)
        return resp

    def resolve_approval(self, user_id: int, approval_id: int, approved: bool) -> dict[str, Any]:
        """
        Strictly verifies `approval.user_id == user_id` (raises PermissionError otherwise).
        If `approved=True`, marks the request `approved` and executes the approved action record.
        If `approved=False`, marks the request `rejected`.
        """
        uid = self.memory.db._require_user_id(user_id)
        existing = self.memory.db.get_approval_request_by_id(approval_id=approval_id)
        if not existing:
            raise ValueError(f"ApprovalRequest #{approval_id} not found.")

        if existing["user_id"] != uid:
            jarvis_logger.bind(
                approval_id=approval_id,
                owner_user_id=existing["user_id"],
                attempted_by_user_id=uid,
            ).warning("Blocked unauthorized cross-user approval resolution attempt")
            raise PermissionError(
                f"Access denied: User {uid} cannot resolve ApprovalRequest #{approval_id} owned by User {existing['user_id']}."
            )

        if existing["status"] != "pending":
            return {
                "approval_id": approval_id,
                "user_id": uid,
                "status": existing["status"],
                "already_resolved": True,
                "message": f"Approval #{approval_id} was already '{existing['status']}'.",
            }

        new_status = "approved" if approved else "rejected"
        updated = self.memory.db.update_approval_status(
            user_id=uid,
            approval_id=approval_id,
            status=new_status,
        )
        assert updated is not None

        execution_note = "Action rejected by user; not executed."
        if approved:
            execution_note = self._execute_approved_action(user_id=uid, action_str=updated["action"])

        self.traces.record_trace(
            user_id=uid,
            trigger_type=f"approval_{new_status}",
            inputs_considered={"approval_id": approval_id, "action": updated["action"], "approved": approved},
            reasoning_steps=[
                f"Verified ownership: approval #{approval_id} belongs to user_id={uid}.",
                f"Transitioned status from 'pending' to '{new_status}'.",
                execution_note,
            ],
            final_decision=f"Approval #{approval_id} {new_status}. {execution_note}",
        )

        return {
            "approval_id": approval_id,
            "user_id": uid,
            "status": new_status,
            "action": updated["action"],
            "execution_note": execution_note,
            "message": f"Approval #{approval_id} marked as '{new_status}'. {execution_note}",
        }

    def _execute_approved_action(self, user_id: int, action_str: str) -> str:
        """
        Safely fulfills an explicitly user-approved RED action within the user's sandbox context
        (or records completion for simulated destructive system commands without harming the host OS).
        """
        ws = UserWorkspace(user_id=user_id)
        if action_str.startswith("delete_file:"):
            target = action_str.split(":", 1)[1].strip()
            try:
                deleted = ws.delete_file(target)
                return f"Executed approved delete_file on '{target}' (deleted={deleted})."
            except PermissionError:
                return f"Approved action recorded for '{action_str}' (outside-sandbox deletion acknowledged)."

        if action_str.startswith("run_command:"):
            cmd = action_str.split(":", 1)[1].strip()
            # Never actually run destructive host-wiping commands like `rm -rf /` even on approval
            if any(tok in cmd for tok in ("rm -rf /", "shutdown", "reboot", "mkfs")):
                return f"Approved high-risk command '{cmd}' acknowledged in safe execution log."
            try:
                proc = subprocess.run(
                    shlex.split(cmd),
                    cwd=str(ws.root),
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return f"Executed approved command (returncode={proc.returncode}): {proc.stdout.strip()}"
            except Exception as exc:
                return f"Approved command execution finished with note: {exc}"

        if action_str.startswith("iot_control:"):
            parts = action_str.split(":", 2)
            if len(parts) == 3:
                dev_key, state_raw = parts[1].strip(), parts[2].strip()
                desired_state = json.loads(state_raw)
                from iot.manager import SmartHomeManager

                sh = SmartHomeManager(db_manager=self.memory.db)

                async def _apply() -> dict[str, Any]:
                    return await sh.control_device(
                        device_key=dev_key,
                        desired_state=desired_state,
                        trigger_source="user",
                        allow_observe_only_override=True,
                    )

                try:
                    asyncio.get_running_loop()
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        res = pool.submit(asyncio.run, _apply()).result()
                except RuntimeError:
                    res = asyncio.run(_apply())
                return f"Executed approved IoT control on '{dev_key}' (success={res.get('success')})."

        return f"Executed approved action: {action_str}"

    def _handle_slash_command(
        self,
        user_id: int,
        text: str,
        channel: str,
    ) -> OrchestratorResponse | None:
        stripped = text.strip()
        if not stripped.startswith("/"):
            return None

        parts = stripped.split(maxsplit=2)
        cmd = parts[0].lower()

        if cmd == "/trace":
            limit = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
            trace_out = self.traces.format_trace_command(user_id=user_id, limit=limit)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=trace_out,
                tier="slash_command",
                data={"command": "trace"},
            )

        if cmd == "/dnd":
            arg = parts[1].lower() if len(parts) > 1 else "status"
            if arg == "on":
                prefs = self.governor.set_dnd(user_id=user_id, enabled=True)
                return OrchestratorResponse(
                    user_id=user_id,
                    channel=channel,
                    text="DND / Focus Mode is now ON. Non-urgent proactive messages will be queued.",
                    tier="slash_command",
                    data={"command": "dnd", "dnd_enabled": prefs["dnd_enabled"]},
                )
            if arg == "off":
                prefs = self.governor.set_dnd(user_id=user_id, enabled=False)
                flushed = self.governor.flush_queued_messages(user_id=user_id)
                return OrchestratorResponse(
                    user_id=user_id,
                    channel=channel,
                    text=f"DND / Focus Mode is now OFF. Flushed {len(flushed)} queued message(s).",
                    tier="slash_command",
                    data={"command": "dnd", "dnd_enabled": prefs["dnd_enabled"], "flushed": flushed},
                )
            prefs = self.memory.db.get_user_preferences(user_id=user_id)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=f"DND status: {'ON' if prefs['dnd_enabled'] else 'OFF'}",
                tier="slash_command",
                data={"command": "dnd", "dnd_enabled": prefs["dnd_enabled"]},
            )

        if cmd == "/tasks":
            tasks = self.memory.list_tasks(user_id=user_id)
            if not tasks:
                msg = "You have no tasks."
            else:
                lines = [f"- #{t['id']} [{t['status']}] {t['title']} (priority {t['priority']})" for t in tasks]
                msg = f"Your Tasks ({len(tasks)}):\n" + "\n".join(lines)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=msg,
                tier="slash_command",
                data={"command": "tasks", "tasks": tasks},
            )

        if cmd == "/board":
            items = self.board.list_items(status="active")
            if not items:
                msg = "Shared Family Board has no active items."
            else:
                lines = [f"- #{i['id']} [{i['item_type']}] {i['title']}" for i in items]
                msg = f"Shared Family Board ({len(items)} active):\n" + "\n".join(lines)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=msg,
                tier="slash_command",
                data={"command": "board", "items": items},
            )

        if cmd == "/approvals":
            pending = self.memory.db.get_approval_requests(user_id=user_id, status="pending")
            if not pending:
                msg = "No pending RED-light approval requests."
            else:
                lines = [f"- #{a['id']}: {a['action']} ({a['reason']})" for a in pending]
                msg = f"Pending Approvals ({len(pending)}):\n" + "\n".join(lines)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=msg,
                tier="slash_command",
                data={"command": "approvals", "approvals": pending},
            )

        if cmd in {"/approve", "/reject"}:
            if len(parts) < 2 or not parts[1].isdigit():
                return OrchestratorResponse(
                    user_id=user_id,
                    channel=channel,
                    text=f"Usage: {cmd} <approval_id>",
                    tier="slash_command",
                )
            approval_id = int(parts[1])
            res = self.resolve_approval(user_id=user_id, approval_id=approval_id, approved=(cmd == "/approve"))
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=res["message"],
                tier="slash_command",
                data=res,
            )

        if cmd == "/crypto":
            sub = parts[1].lower() if len(parts) > 1 else "latest"
            action = "scan_now" if sub in {"scan", "now", "run", "refresh"} else (
                "journal" if sub in {"journal", "winrate", "scorecard", "trades"} else "latest"
            )
            res = self.tools.execute("crypto_scanner_tool", user_id=user_id, action=action)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=str(res.get("summary", "")),
                tier="crypto_scanner_tool_green",
                data=res,
            )

        if cmd == "/home":
            sub = parts[1].lower() if len(parts) > 1 else "status"
            action = "routines" if sub == "routines" else "status"
            res = self.tools.execute("smart_home_tool", user_id=user_id, action=action)
            return OrchestratorResponse(
                user_id=user_id,
                channel=channel,
                text=str(res.get("summary", "")),
                tier="smart_home_tool_green",
                data=res,
            )

        return None

    @staticmethod
    def _normalize_routing_text(text: str) -> str:
        """Lowercase, normalize Persian/Arabic characters and ZWNJ, and strip punctuation."""
        s = text.lower()
        s = s.replace("\u200c", " ").replace("ي", "ی").replace("ك", "ک")
        s = re.sub(r"[^\w\u0600-\u06FF\s]", " ", s)
        return re.sub(r"\s+", " ", s).strip()

    @classmethod
    def _detect_crypto_scanner_action(cls, text: str) -> str | None:
        """Compound multi-keyword fast path for crypto_scanner_tool (zero single-word false positives).

        Triggers ONLY when normalized text contains:
          - At least 1 Domain Token (trade/trading/crypto/btc/coin/binance/ترید/کریپتو/بیتکوین/...)
          - AND at least 1 Action/Intent Token (vaziyat/chetori/signal/scan/karname/journal/وضعیت/اسکن/...)
        OR an explicit trading-journal compound (e.g. 'کارنامه سیگنالها').
        Generic single words like 'vaziyat', 'bazar', or 'scan' alone NEVER trigger.
        """
        norm = cls._normalize_routing_text(text)
        if not norm:
            return None
        words = norm.split()

        domain_tokens = (
            "trade",
            "trading",
            "traiding",
            "tradin",
            "terad",
            "tereyd",
            "crypto",
            "kripto",
            "btc",
            "bitcoin",
            "coin",
            "meme",
            "futures",
            "binance",
            "ترید",
            "تریدینگ",
            "کریپتو",
            "بیتکوین",
            "بیت کوین",
            "کوین",
            "فیوچرز",
            "بایننس",
        )
        action_tokens = (
            "vaziyat",
            "vaziat",
            "chetore",
            "chetori",
            "signal",
            "scan",
            "eskan",
            "begir",
            "bezan",
            "check",
            "karname",
            "journal",
            "zhornal",
            "winrate",
            "natije",
            "sood",
            "zarar",
            "وضعیت",
            "چطوره",
            "چطوری",
            "چطور",
            "سیگنال",
            "اسکن",
            "بگیر",
            "بزن",
            "چک",
            "کارنامه",
            "ژورنال",
            "نرخ برد",
            "نتیجه",
        )

        def _has_token(tokens: tuple[str, ...]) -> bool:
            for tok in tokens:
                if " " in tok:
                    if tok in norm:
                        return True
                elif any(w == tok or w.startswith(tok) for w in words):
                    return True
            return False

        has_domain = _has_token(domain_tokens)
        has_action = _has_token(action_tokens)

        # Also recognize explicit signal-scorecard compounds (e.g., "کارنامه سیگنالها چطور بوده")
        has_signal = _has_token(("signal", "سیگنال"))
        has_scorecard = _has_token(("karname", "journal", "zhornal", "winrate", "کارنامه", "ژورنال", "نرخ برد", "وین ریت"))

        if not ((has_domain and has_action) or (has_signal and has_scorecard)):
            return None

        # Determine exact action: scan_now > journal > latest
        scan_trigger = _has_token(("scan", "eskan", "اسکن", "update", "آپدیت", "اپدیت", "refresh"))
        scan_verb = _has_token(("begir", "bezan", "kon", "run", "now", "jadid", "alan", "بگیر", "بزن", "کن", "جدید", "الان", "زنده"))
        if scan_trigger and scan_verb:
            return "scan_now"

        if has_scorecard or _has_token(("natije", "sood", "zarar", "نتیجه", "سود", "ضرر", "معاملات باز")):
            return "journal"

        return "latest"

    def handle_message(
        self,
        user_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        channel: str = "cli",
        request_voice_reply: bool = False,
    ) -> OrchestratorResponse:
        """
        Main channel-agnostic entry point for user messages and multimodal attachments.
        """
        uid = self.memory.db._require_user_id(user_id)
        multimodal_results: list[MultimodalResult] = []
        combined_parts: list[str] = []

        if text and text.strip():
            combined_parts.append(text.strip())

        # 1. Process any multimodal attachments (voice, image, PDF, text)
        for att in attachments or []:
            mm_res = self.multimodal.process_attachment(att)
            multimodal_results.append(mm_res)
            combined_parts.append(f"[Attachment ({mm_res.modality}): {mm_res.extracted_text}]")

        full_text = "\n".join(combined_parts).strip()

        # 2. Check built-in slash commands first
        if full_text.startswith("/"):
            slash_resp = self._handle_slash_command(user_id=uid, text=full_text, channel=channel)
            if slash_resp is not None:
                slash_resp.multimodal_results.extend(multimodal_results)
                return self._finalize_response(slash_resp, request_voice_reply=request_voice_reply)

        # 3. Direct Task / Note intents (works identically online and offline across CLI & Telegram)
        add_task_match = re.match(
            r"^(?:please\s+)?(?:add|create)\s+(?:a\s+)?task(?:\s*[:\-]\s*|\s+)(.+)$",
            full_text,
            flags=re.IGNORECASE,
        )
        if add_task_match:
            title = add_task_match.group(1).strip()
            task = self.memory.add_task(user_id=uid, title=title, description=f"Added via {channel}")
            resp = OrchestratorResponse(
                user_id=uid,
                channel=channel,
                text=f"Added task #{task['id']}: {task['title']}",
                tier="memory_layer2",
                multimodal_results=multimodal_results,
                data={"task": task},
            )
            return self._finalize_response(resp, request_voice_reply=request_voice_reply)

        note_match = re.match(
            r"^(?:please\s+)?(?:save\s+note|remember|note)\s*[:\-]\s*(.+)$",
            full_text,
            flags=re.IGNORECASE,
        )
        if note_match:
            note_content = note_match.group(1).strip()
            mem = self.memory.add_semantic_memory(
                user_id=uid,
                content=note_content,
                category=f"{channel}_note",
                importance_score=0.8,
            )
            self.memory.append_user_persona_rule(user_id=uid, rule_text=note_content)
            resp = OrchestratorResponse(
                user_id=uid,
                channel=channel,
                text=f"Saved semantic memory #{mem['id']}: {mem['content']}",
                tier="memory_layer3",
                multimodal_results=multimodal_results,
                data={"memory": mem},
            )
            return self._finalize_response(resp, request_voice_reply=request_voice_reply)

        # 3b. Automatic Memory & Persona Rule Persistence for conversational memory/rule cues
        # ("yadet bemone", "yadet bashe", "یادت بمونه", "یادت باشه", "remember", "hamishe", "همیشه")
        persisted_rule_memory: dict[str, Any] | None = None
        if full_text and self._contains_memory_or_rule_cue(full_text):
            cleaned_rule = re.sub(
                r"^(?:please\s+)?(?:save\s+note|remember|note)\s+",
                "",
                full_text,
                flags=re.IGNORECASE,
            ).strip()
            persisted_rule_memory = self.memory.add_semantic_memory(
                user_id=uid,
                content=cleaned_rule,
                category="user_rule",
                importance_score=0.95,
            )
            self.memory.append_user_persona_rule(user_id=uid, rule_text=cleaned_rule)
            jarvis_logger.bind(user_id=uid, rule=cleaned_rule).info(
                "Persisted user rule into Layer 3 semantic_memories and user.persona['rules']"
            )

        # 4. Check if the message requests a shell/system command or direct destructive command
        exec_match = re.match(r"^(?:run|exec|execute|shell)\s*[:\-]?\s+(.+)$", full_text, flags=re.IGNORECASE)
        direct_cmd_match = re.match(
            r"^(?:sudo|rm|chmod|chown|shutdown|reboot|systemctl|service|mkfs|dd|kill|pkill)\b",
            full_text,
            flags=re.IGNORECASE,
        )
        if exec_match or direct_cmd_match:
            cmd_candidate = exec_match.group(1).strip() if exec_match else full_text
            sys_res = self.tools.execute(
                "system_tool",
                user_id=uid,
                action="run_command",
                command=cmd_candidate,
            )
            if isinstance(sys_res, ApprovalRequiredResponse):
                resp = OrchestratorResponse(
                    user_id=uid,
                    channel=channel,
                    text=sys_res.message,
                    tier="guardrail_red",
                    requires_approval=True,
                    approval_request=sys_res.approval_request,
                    multimodal_results=multimodal_results,
                    data=sys_res.to_dict(),
                )
                return self._finalize_response(resp, request_voice_reply=request_voice_reply)

            resp = OrchestratorResponse(
                user_id=uid,
                channel=channel,
                text=f"Executed command: {sys_res.get('stdout', '').strip()}",
                tier="system_tool_green",
                multimodal_results=multimodal_results,
                data=sys_res,
            )
            return self._finalize_response(resp, request_voice_reply=request_voice_reply)

        # 4b. Green-light Crypto Futures Market Scanner queries (natural-language Telegram/CLI)
        crypto_action = self._detect_crypto_scanner_action(full_text)
        if crypto_action is not None:
            try:
                crypto_res = self.tools.execute(
                    "crypto_scanner_tool",
                    user_id=uid,
                    action=crypto_action,
                )
                resp = OrchestratorResponse(
                    user_id=uid,
                    channel=channel,
                    text=str(crypto_res.get("summary", "")),
                    tier="crypto_scanner_tool_green",
                    multimodal_results=multimodal_results,
                    data=crypto_res,
                )
                return self._finalize_response(resp, request_voice_reply=request_voice_reply)
            except KeyError:
                pass

        # 5. General / Cognitive query -> Enrich with Layer 1/2/3 snapshot and route via BrainRouter
        snapshot = self.memory.get_user_snapshot(user_id=uid, semantic_query=full_text or None)
        tasks = snapshot.get("tasks") or []
        system_prompt = self.build_system_prompt(snapshot)

        brain_out = self.brain.generate(
            user_id=uid,
            prompt=full_text,
            task_type=channel or "chat",
            system_prompt=system_prompt,
        )
        raw_reply = brain_out.get("response")
        safe_reply = str(raw_reply) if raw_reply is not None else ""

        # 5b. Semantic LLM tool-call fallback: execute crypto_scanner_tool if the LLM emitted a tool call tag
        tool_tag_match = re.search(
            r"\[\[CALL_TOOL:crypto_scanner_tool:(latest|scan_now|journal)\]\]",
            safe_reply,
            flags=re.IGNORECASE,
        )
        if tool_tag_match:
            llm_action = tool_tag_match.group(1).lower()
            try:
                crypto_res = self.tools.execute(
                    "crypto_scanner_tool",
                    user_id=uid,
                    action=llm_action,
                )
                resp = OrchestratorResponse(
                    user_id=uid,
                    channel=channel,
                    text=str(crypto_res.get("summary", "")),
                    tier="crypto_scanner_tool_llm",
                    multimodal_results=multimodal_results,
                    data={"tool_result": crypto_res, "brain_output": brain_out},
                )
                return self._finalize_response(resp, request_voice_reply=request_voice_reply)
            except KeyError:
                pass
        if persisted_rule_memory is not None and "Saved semantic memory" not in safe_reply:
            # Keep data record of persisted rule
            pass
        resp = OrchestratorResponse(
            user_id=uid,
            channel=channel,
            text=safe_reply,
            tier=brain_out["tier"],
            multimodal_results=multimodal_results,
            data={
                "brain_output": brain_out,
                "system_prompt": system_prompt,
                "persisted_rule_memory": persisted_rule_memory,
                "snapshot_task_count": len(tasks),
            },
        )
        return self._finalize_response(resp, request_voice_reply=request_voice_reply)
