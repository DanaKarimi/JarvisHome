from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Callable
import httpx
from brain.router import BrainRouter
from config.settings import settings
from core.logger import jarvis_logger
from core.thought_trace import ThoughtTraceManager
from family.shared_board import SharedFamilyBoard
from memory.memory_manager import MemoryManager
from proactive.governor import AntiSpamGovernor


_PERSIAN_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_OFFLINE_LEAK_MARKERS = (
    "[offline local fallback]",
    "system operational offline",
    "local fallback engine",
    "offline_mode",
)
_GARBLED_FOREIGN_WORDS = {
    "und",
    "der",
    "die",
    "das",
    "ist",
    "nicht",
    "mit",
    "für",
    "aber",
    "oder",
    "wenn",
    "auch",
    "sind",
    "wird",
    "zur",
    "ein",
    "eine",
}


def _persian_direction(direction: str) -> str:
    return "خرید (LONG)" if str(direction).upper() == "LONG" else "فروش (SHORT)"


def _persian_trigger(trigger: str) -> str:
    t = str(trigger or "")
    if "Donchian" in t:
        return "شکست کانال ۲۰ کندلی دانچین (4h) هم‌جهت با روند روزانه"
    has_sweep = "Liquidity Sweep" in t
    has_pullback = "Pullback" in t
    if has_sweep and has_pullback:
        return "جمع‌آوری نقدینگی و برگشت از مقاومت/حمایت با حجم بالا"
    if has_sweep:
        return "جمع‌آوری نقدینگی و برگشت کندل"
    if has_pullback:
        return "برگشت از مقاومت/حمایت با حجم بالا"
    if "Squeeze" in t or "Volume Explosion" in t:
        return "شکست فشردگی نوسان با انفجار حجم"
    return t or "تایید ساختار قیمت"


def _persian_regime(regime: str) -> str:
    r = str(regime or "")
    if "Bullish" in r:
        return "روند صعودی (Bullish)"
    if "Bearish" in r:
        return "روند نزولی (Bearish)"
    if "Choppy" in r:
        return "رنج و پرریسک (Choppy)"
    return r or "نامشخص"


def _is_clean_persian_commentary(text: str, brain_out: dict[str, Any] | None = None) -> bool:
    """Reject offline leak strings, garbled/mixed-language output, or empty responses."""
    if not text or not text.strip():
        return False
    if brain_out and brain_out.get("provider") == "local_fallback_engine":
        return False
    lower = text.lower()
    if any(marker in lower for marker in _OFFLINE_LEAK_MARKERS):
        return False

    persian_chars = len(_PERSIAN_CHAR_RE.findall(text))
    if persian_chars < 15:
        return False

    latin_words = [w.lower() for w in _LATIN_WORD_RE.findall(text)]
    if any(w in _GARBLED_FOREIGN_WORDS for w in latin_words):
        return False

    latin_chars = sum(len(w) for w in latin_words)
    if latin_chars > 0 and (latin_chars / max(1, persian_chars + latin_chars)) > 0.30:
        return False

    return True


def _fmt_num(val: Any) -> str:
    try:
        p = float(val)
    except (TypeError, ValueError):
        return "N/A"
    ap = abs(p)
    if ap >= 1000:
        return f"{p:,.2f}"
    if ap >= 10:
        return f"{p:,.3f}"
    if ap >= 1:
        return f"{p:.4f}"
    if ap >= 0.01:
        return f"{p:.5f}"
    return f"{p:.6f}"


def _send_telegram_http11(chat_id: int, text: str, token: str | None = None) -> bool:
    """Send a Telegram message via HTTP/1.1 (`http2=False`) without local_address binding (Hiddify TUN safe)."""
    bot_token = (token or settings.TELEGRAM_BOT_TOKEN or "").strip()
    if not bot_token:
        jarvis_logger.warning("Cannot send scanner Telegram alert: TELEGRAM_BOT_TOKEN is empty")
        return False
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        with httpx.Client(http2=False, timeout=20.0) as client:
            resp = client.post(
                url,
                json={
                    "chat_id": int(chat_id),
                    "text": text[:4090],
                    "disable_web_page_preview": True,
                },
            )
            if resp.status_code == 200:
                return True
            jarvis_logger.bind(status_code=resp.status_code, body=resp.text[:200]).warning(
                "Telegram sendMessage returned non-200 for scanner alert"
            )
            return False
    except Exception as exc:
        jarvis_logger.bind(error=str(exc)).warning("Failed to send scanner alert to Telegram")
        return False


class CognitiveHeartbeat:
    """
    Proactive Cognitive Heartbeat:
    - Polls `wakeups` where `status='scheduled'` and `trigger_at <= now`.
    - Marks due wakeups as `triggered`, builds a persona-aware proactive message
      (using the user's Layer 2 `persona` + active tasks + Layer 1 working focus),
      records a `ThoughtTrace`, and routes delivery through `AntiSpamGovernor`.
    - When a `BrainRouter` is attached (such as in `run_daemon.py`), routine heartbeat
      evaluations explicitly pass `task_type="cognitive_heartbeat"` so they run on the
      Local LLM (`Ollama`) with zero online API credits.
    - Supports event-driven triggers via `handle_event(user_id, event_type, metadata, now)`,
      including `SharedFamilyBoard` upcoming event awareness on `morning_wakeup`.
    """

    def __init__(
        self,
        memory_manager: MemoryManager | None = None,
        governor: AntiSpamGovernor | None = None,
        trace_manager: ThoughtTraceManager | None = None,
        family_board: SharedFamilyBoard | None = None,
        brain_router: BrainRouter | None = None,
        scanner_queue_dir: Path | str | None = None,
        telegram_sender: Callable[[int, str], bool] | None = None,
        pattern_engine: Any = None,
    ):
        self.memory = memory_manager or MemoryManager()
        self.traces = trace_manager or ThoughtTraceManager(db_manager=self.memory.db)
        self.governor = governor or AntiSpamGovernor(
            db_manager=self.memory.db,
            trace_manager=self.traces,
        )
        self.family_board = family_board or SharedFamilyBoard(db_manager=self.memory.db)
        self.brain = brain_router
        self.scanner_queue_dir = (
            Path(scanner_queue_dir)
            if scanner_queue_dir is not None
            else (settings.BASE_DIR / "data" / "scanner_queue")
        )
        self._telegram_sender = telegram_sender or _send_telegram_http11
        self.pattern_engine = pattern_engine
        self._last_pattern_discovery_at: datetime | None = None

    def _compose_persona_message(
        self,
        user: dict[str, Any],
        tasks: list[dict[str, Any]],
        working_state: dict[str, Any],
        header: str,
        detail: str,
        shared_events: list[dict[str, Any]] | None = None,
    ) -> str:
        persona = user.get("persona") or {}
        tone = persona.get("tone", "helpful and clear")
        style = persona.get("style", "structured")
        rules = persona.get("motivation_rules", [])
        rule_hint = f" | Rule: {rules[0]}" if rules else ""

        pending_titles = [t["title"] for t in tasks if t.get("status") != "completed"]
        top_tasks_str = ", ".join(pending_titles[:3]) if pending_titles else "No pending tasks"
        focus = working_state.get("todays_focus") or "General execution"

        shared_clause = ""
        if shared_events:
            event_titles = ", ".join(ev["title"] for ev in shared_events[:3])
            shared_clause = f" Shared Family Events ({len(shared_events)}): {event_titles}."

        return (
            f"[{user['display_name']} | Tone: {tone} | Style: {style}{rule_hint}] "
            f"{header} — {detail}. "
            f"Current Focus: {focus}. Active Tasks ({len(pending_titles)}): {top_tasks_str}.{shared_clause}"
        )

    def run_tick(
        self,
        now: datetime | None = None,
        user_id: int | None = None,
        task_type: str = "cognitive_heartbeat",
    ) -> list[dict[str, Any]]:
        """
        Deterministically processes all scheduled wakeups with `trigger_at <= now`.
        Works identically in live background loops and automated tests.
        """
        current_time = now or datetime.now(timezone.utc)
        due_wakeups = self.memory.db.get_due_wakeups(now=current_time, user_id=user_id)
        processed: list[dict[str, Any]] = []

        for wakeup in due_wakeups:
            uid = wakeup["user_id"]
            wid = wakeup["id"]
            updated_wakeup = self.memory.db.update_wakeup_status(
                user_id=uid,
                wakeup_id=wid,
                status="triggered",
            )
            user = self.memory.get_user(uid) or {
                "id": uid,
                "display_name": f"User#{uid}",
                "persona": {},
            }
            tasks = self.memory.list_tasks(uid)
            working_state = self.memory.get_working_state(uid)

            priority = str((wakeup.get("context") or {}).get("priority", "normal"))
            content = self._compose_persona_message(
                user=user,
                tasks=tasks,
                working_state=working_state,
                header=f"Self-Wakeup #{wid} Triggered",
                detail=wakeup["reason"],
            )

            brain_evaluation: dict[str, Any] | None = None
            if self.brain is not None:
                brain_evaluation = self.brain.generate(
                    user_id=uid,
                    prompt=(
                        f"Routine cognitive heartbeat wakeup #{wid}: {wakeup['reason']}. "
                        f"Summarize the reminder priority concisely."
                    ),
                    task_type=task_type,
                )

            trace = self.traces.record_trace(
                user_id=uid,
                trigger_type="self_wakeup_triggered",
                inputs_considered={
                    "wakeup_id": wid,
                    "reason": wakeup["reason"],
                    "trigger_at": str(wakeup["trigger_at"]),
                    "context": wakeup.get("context") or {},
                    "persona_tone": (user.get("persona") or {}).get("tone"),
                    "pending_task_count": len(tasks),
                    "todays_focus": working_state.get("todays_focus"),
                    "brain_provider": brain_evaluation.get("provider") if brain_evaluation else None,
                    "brain_model": brain_evaluation.get("model") if brain_evaluation else None,
                },
                reasoning_steps=[
                    f"Detected scheduled self-wakeup #{wid} due at {wakeup['trigger_at']} <= {current_time}.",
                    f"Loaded user persona ({(user.get('persona') or {}).get('tone', 'default')}) and {len(tasks)} task(s).",
                    "Composed persona-aligned proactive reminder and submitted to AntiSpamGovernor.",
                ],
                final_decision=f"Triggered wakeup #{wid} and dispatched proactive message (priority={priority}).",
            )

            message_record = self.governor.evaluate_and_send(
                user_id=uid,
                content=content,
                priority=priority,
                trace_id=trace["id"],
                now=current_time,
            )

            jarvis_logger.bind(
                user_id=uid,
                wakeup_id=wid,
                trace_id=trace["id"],
                message_status=message_record["status"],
            ).info("CognitiveHeartbeat processed due wakeup")

            processed.append(
                {
                    "wakeup": updated_wakeup,
                    "trace": trace,
                    "message": message_record,
                    "brain_evaluation": brain_evaluation,
                }
            )

        # Also consume any atomic crypto scanner drop-box events
        try:
            self.consume_scanner_queue(now=current_time)
        except Exception as exc:
            jarvis_logger.bind(error=str(exc)).warning("Transient error in consume_scanner_queue()")

        # Periodic Autonomous Pattern Discovery (runs on Local Ollama with zero online API credits)
        if self.pattern_engine is not None:
            interval_secs = max(60, int(settings.PATTERN_DISCOVERY_INTERVAL_MINUTES) * 60)
            should_run_discovery = (
                self._last_pattern_discovery_at is None
                or (current_time - self._last_pattern_discovery_at).total_seconds() >= interval_secs
            )
            if should_run_discovery:
                try:
                    self.pattern_engine.discover_patterns(now=current_time)
                    self._last_pattern_discovery_at = current_time
                except Exception as exc:
                    jarvis_logger.bind(error=str(exc)).warning("Transient error in PatternDiscoveryEngine")

        return processed

    def _get_primary_admin_user(self) -> dict[str, Any] | None:
        """Return the primary admin user (first user in PostgreSQL `users` with a telegram_id)."""
        users = self.memory.list_users()
        for u in users:
            if u.get("telegram_id") is not None:
                return u
        return users[0] if users else None

    @staticmethod
    def _render_deterministic_scanner_card(event: dict[str, Any]) -> str:
        """Render a clean, 100% deterministic Persian Telegram card (zero LLM calls/hallucinations)."""
        etype = str(event.get("event_type", "signal_alert"))

        if etype == "position_exit_alert":
            ticker = str(event.get("symbol", "")).split("/")[0].replace(":USDT", "").upper()
            direction_fa = _persian_direction(str(event.get("direction", "")))
            reason_raw = str(event.get("exit_reason", ""))
            reason_fa = "فعال شدن حد ضرر (SL)" if reason_raw == "SL_HIT" else "خروج پویا: شکست کانال ۱۰ کندلی خلاف جهت"
            net_r = float(event.get("net_r") or 0.0)
            gross_r = float(event.get("gross_r") or 0.0)
            icon = "✅" if net_r > 0 else "🛑"
            sc = event.get("scorecard") or {}
            wr = f"{sc['win_rate']:.1f}%" if sc.get("win_rate") is not None else "N/A"
            open_cnt = event.get("open_positions_count", sc.get("open", 0))
            max_open = event.get("max_open_positions", 2)
            return (
                f"{icon} بسته شدن معامله تمرینی (4h Donchian 20/10)\n"
                f"📌 ارز: {ticker} | جهت: {direction_fa}\n"
                f"🔎 علت خروج: {reason_fa}\n"
                f"• قیمت ورود: {_fmt_num(event.get('entry'))} ➔ قیمت خروج: {_fmt_num(event.get('exit_price'))}\n"
                f"• نتیجه خالص: {net_r:+.2f}R (ناخالص {gross_r:+.2f}R) | مدت نگهداری: {event.get('hold_hours', 0)} ساعت\n"
                f"• معاملات باز فعلی: {open_cnt}/{max_open}\n"
                f"📈 کارنامه: WR {wr} | Net R: {float(sc.get('total_net_r') or 0.0):+.2f}R | Avg R: {float(sc.get('avg_r') or 0.0):+.3f}R\n"
                f"• نمودار: {event.get('tradingview_url', '')}"
            )

        if etype == "scanner_health_alert":
            status = str(event.get("status", "outage"))
            if status == "recovered":
                prev = int(event.get("previous_failures") or 0)
                return (
                    "✅ ارتباط اسکنر کریپتو مجدداً برقرار شد\n"
                    f"• اسکن ۴ ساعته پس از {prev} خطای متوالی دوباره با موفقیت انجام شد."
                )
            fails = int(event.get("consecutive_failures") or 0)
            last_err = str(event.get("last_error") or "خطای شبکه")[:160]
            last_ok = event.get("last_success_utc") or "نامشخص"
            return (
                "⚠️ هشدار قطع ارتباط اسکنر کریپتو\n"
                f"• تعداد خطای متوالی: {fails} نوبت ۴ ساعته ({fails * 4} ساعت)\n"
                f"• آخرین اسکن موفق (UTC): {last_ok}\n"
                f"• علت خطا: {last_err}\n"
                "• لطفاً وضعیت نود VPN (Hiddify) را روی سرور بررسی کنید."
            )

        btc = event.get("btc_regime") or {}
        btc_regime_fa = _persian_regime(str(btc.get("regime", "")))
        btc_price_str = f"${_fmt_num(btc.get('price'))}"
        btc_funding = float(btc.get("funding_rate_pct") or 0.0)
        open_cnt = event.get("open_positions_count")
        max_open = event.get("max_open_positions", 2)
        if open_cnt is None:
            open_cnt = (event.get("scorecard") or {}).get("open", 0)
        open_str = f"{open_cnt}/{max_open}"

        if etype == "signal_alert":
            setups = (event.get("qualified_majors") or []) + (event.get("qualified_memes") or [])
            cards: list[str] = [
                "🚨 سیگنال جدید — استراتژی 4h Donchian 20/10 (تمرینی / Paper)",
                f"📊 وضعیت بیت‌کوین: {btc_regime_fa} ({btc_price_str} | فاندینگ {btc_funding:+.4f}%)",
                f"📂 معاملات باز فعلی: {open_str} | ریسک: ۱٪ به ازای هر معامله (1x)",
            ]
            for s in setups[:1]:
                ticker = str(s.get("ticker", ""))
                direction_fa = _persian_direction(str(s.get("direction", "")))
                trigger_fa = _persian_trigger(str(s.get("trigger", "")))
                entry_val = float(s.get("entry") or 0.0)
                sl_val = float(s.get("sl") or 0.0)
                sl_pct = s.get("sl_distance_pct")
                if sl_pct is None and entry_val > 0:
                    sl_pct = abs(entry_val - sl_val) / entry_val * 100.0
                sl_pct_str = f"{float(sl_pct):.2f}%" if sl_pct is not None else "N/A"
                size_usdt = float(s.get("position_usdt") or 0.0)
                exit_lvl = s.get("current_exit_level")

                if s.get("strategy") == "donchian_4h_20_10" or exit_lvl is not None:
                    cards.append(
                        f"\n📌 ارز: {ticker} | جهت: {direction_fa}\n"
                        f"🔎 دلیل ورود: {trigger_fa}\n"
                        f"• قیمت ورود: {_fmt_num(entry_val)}\n"
                        f"• حد ضرر اولیه (SL): {_fmt_num(sl_val)} ({sl_pct_str})\n"
                        f"• خروج پویا: شکست کانال ۱۰ کندلی خلاف جهت (سطح فعلی: {_fmt_num(exit_lvl)})\n"
                        f"• مبلغ پیشنهادی ورود (اهرم 1x): ${size_usdt:.2f}\n"
                        f"• نمودار: {s.get('tradingview_url', '')}"
                    )
                else:
                    pf = s.get("best_pf")
                    pf_str = f" | بک‌تست PF: {float(pf):.2f}" if pf is not None else ""
                    cards.append(
                        f"\n📌 ارز: {ticker} | جهت: {direction_fa}{pf_str}\n"
                        f"🔎 دلیل ورود: {trigger_fa}\n"
                        f"• قیمت ورود: {_fmt_num(entry_val)}\n"
                        f"• حد ضرر (SL): {_fmt_num(sl_val)} ({sl_pct_str})\n"
                        f"• حد سود اول (TP1): {_fmt_num(s.get('tp1'))}\n"
                        f"• حد سود دوم (TP2): {_fmt_num(s.get('tp2'))}\n"
                        f"• مبلغ پیشنهادی ورود (اهرم 1x): ${size_usdt:.2f}\n"
                        f"• نمودار: {s.get('tradingview_url', '')}"
                    )
            return "\n".join(cards)

        # daily_midnight_summary (20:00 UTC / 23:30 IRST nightly recap)
        sc = event.get("scorecard") or {}
        wr = f"{sc['win_rate']:.1f}%" if sc.get("win_rate") is not None else "بدون معامله بسته"
        return (
            f"🌙 جمع‌بندی شبانه بازار کریپتو — 4h Donchian 20/10 ({event.get('generated_at_tehran', 'تهران 23:30')})\n"
            f"• وضعیت بیت‌کوین: {btc_regime_fa} ({btc_price_str} | فاندینگ {btc_funding:+.4f}%)\n"
            f"• وین‌ریت: {wr} | برد: {sc.get('wins', 0)} | باخت: {sc.get('losses', 0)}\n"
            f"• Net R: {float(sc.get('total_net_r') or 0.0):+.2f}R | Avg R: {float(sc.get('avg_r') or 0.0):+.3f}R\n"
            f"• معاملات باز: {open_str} | سیگنال جدید این نوبت: {event.get('qualified_count', 0)}"
        )

    def consume_scanner_queue(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Consume queued JSON events from `data/scanner_queue/`, send Persian Telegram alerts, and archive."""
        qdir = self.scanner_queue_dir
        if not qdir.exists():
            return []

        event_files = sorted(p for p in qdir.glob("*.json") if p.is_file())
        if not event_files:
            return []

        admin = self._get_primary_admin_user()
        admin_uid = int(admin["id"]) if admin else 1
        chat_id = admin.get("telegram_id") if admin else None
        if chat_id is None:
            # Fallback to TELEGRAM_ALLOWED_MAP first chat_id if DB telegram_id not yet linked
            try:
                allowed_map = json.loads(settings.TELEGRAM_ALLOWED_MAP or "{}")
                for k in allowed_map.keys():
                    if str(k).lstrip("-").isdigit():
                        chat_id = int(k)
                        break
            except json.JSONDecodeError:
                chat_id = None

        archive_dir = qdir / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        results: list[dict[str, Any]] = []

        for fpath in event_files:
            try:
                event = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception as exc:
                jarvis_logger.bind(file=str(fpath), error=str(exc)).warning("Skipping malformed scanner queue JSON")
                continue

            # Skip legacy near_miss_alert files if any remain in queue (near-miss push disabled)
            if str(event.get("event_type", "")) == "near_miss_alert":
                dest = archive_dir / fpath.name
                os.replace(fpath, dest)
                continue

            # Deterministic Python rendering (no LLM call -> zero hallucinations, zero tokens)
            final_text = self._render_deterministic_scanner_card(event)
            sent = False
            if chat_id is not None:
                sent = bool(self._telegram_sender(int(chat_id), final_text))

            # Archive processed file atomically
            dest = archive_dir / fpath.name
            os.replace(fpath, dest)

            if admin is not None:
                self.traces.record_trace(
                    user_id=admin_uid,
                    trigger_type=f"crypto_scanner:{event.get('event_type', 'unknown')}",
                    inputs_considered={
                        "file": fpath.name,
                        "event_type": event.get("event_type"),
                        "chat_id": chat_id,
                        "renderer": "deterministic_python",
                    },
                    reasoning_steps=[
                        f"Consumed atomic scanner drop-box event '{fpath.name}'.",
                        "Rendered deterministic Persian Telegram card purely in Python (no LLM call).",
                        f"Delivered Telegram alert (sent={sent}) and archived event file.",
                    ],
                    final_decision=f"Processed scanner event '{event.get('event_type')}' (sent={sent}).",
                )

            results.append(
                {
                    "file": fpath.name,
                    "event_type": event.get("event_type"),
                    "chat_id": chat_id,
                    "sent": sent,
                    "archived_to": str(dest),
                    "text": final_text,
                }
            )

        return results

    def handle_event(
        self,
        user_id: int,
        event_type: str = "morning_wakeup",
        metadata: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Handles an immediate cognitive event trigger (such as `morning_wakeup`)
        to generate a motivating briefing tailored to the user's persona and record a ThoughtTrace.
        """
        current_time = now or datetime.now(timezone.utc)
        meta = metadata or {}
        user = self.memory.get_user(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")

        tasks = self.memory.list_tasks(user_id)
        working_state = self.memory.get_working_state(user_id)
        priority = str(meta.get("priority", "normal"))

        shared_events: list[dict[str, Any]] = []
        if event_type == "morning_wakeup":
            shared_events = self.family_board.get_upcoming_events()

        content = self._compose_persona_message(
            user=user,
            tasks=tasks,
            working_state=working_state,
            header=f"Event [{event_type}] Briefing",
            detail=meta.get("note", "Good morning! Here is your daily cognitive alignment"),
            shared_events=shared_events,
        )

        trace = self.traces.record_trace(
            user_id=user_id,
            trigger_type=f"event:{event_type}",
            inputs_considered={
                "event_type": event_type,
                "metadata": meta,
                "persona": user.get("persona"),
                "pending_tasks": [t["title"] for t in tasks],
                "shared_family_events": [e["title"] for e in shared_events],
                "todays_focus": working_state.get("todays_focus"),
            },
            reasoning_steps=[
                f"Received proactive event trigger '{event_type}' for user '{user['username']}'.",
                f"Evaluated {len(tasks)} private task(s), {len(shared_events)} shared family event(s), and Layer 1 focus ('{working_state.get('todays_focus')}').",
                f"Applied persona tone '{(user.get('persona') or {}).get('tone')}' to synthesize morning briefing.",
            ],
            final_decision=f"Generated '{event_type}' briefing and routed via AntiSpamGovernor.",
        )

        message_record = self.governor.evaluate_and_send(
            user_id=user_id,
            content=content,
            priority=priority,
            trace_id=trace["id"],
            now=current_time,
        )

        return {
            "event_type": event_type,
            "trace": trace,
            "message": message_record,
        }
