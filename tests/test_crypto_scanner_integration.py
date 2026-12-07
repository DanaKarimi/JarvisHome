"""Tests for CryptoScannerTool and CognitiveHeartbeat scanner_queue consumer."""

from __future__ import annotations

import json
from pathlib import Path

from brain.router import BrainRouter
from core.guardrails import SafetyLevel
from proactive.heartbeat import CognitiveHeartbeat
from tools.crypto_scanner_tool import CryptoScannerTool
from tools.registry import ToolRegistry


class _DummyMemory:
    def __init__(self, users):
        self._users = users
        self.db = None

    def list_users(self):
        return self._users


class _DummyTraces:
    def __init__(self):
        self.recorded = []

    def record_trace(self, **kwargs):
        self.recorded.append(kwargs)
        return {"id": len(self.recorded), **kwargs}


def test_registry_discovers_crypto_scanner_tool_as_green():
    reg = ToolRegistry(auto_discover=True)
    tool = reg.get_tool("crypto_scanner_tool")
    assert tool.name == "crypto_scanner_tool"
    assert tool.safety_level == SafetyLevel.GREEN


def test_crypto_scanner_tool_latest_and_journal(tmp_path: Path):
    latest_payload = {
        "generated_at_tehran": "2026-12-07 04:00 IRST",
        "btc_regime": {
            "regime": "Bullish Trend",
            "base": {"close": 92000.0, "rsi14": 58.2},
            "higher": {"rsi14": 61.5},
            "funding_rate_pct": 0.01,
        },
        "scorecard": {"win_rate": 66.7, "wins": 2, "losses": 1, "open": 1},
        "qualified_majors": [
            {
                "symbol": "ETH/USDT:USDT",
                "direction": "LONG",
                "trigger": "Liquidity Sweep & Reclaim",
                "entry": 3200.0,
                "sl": 3140.0,
                "tp1": 3290.0,
                "tp2": 3350.0,
                "position_size": {"position_usdt": 100.0},
                "tradingview_url": "https://www.tradingview.com/chart/?symbol=BINANCE:ETHUSDT.P",
            }
        ],
        "qualified_memes": [],
        "near_misses": [],
    }
    (tmp_path / "latest_signal.json").write_text(json.dumps(latest_payload), encoding="utf-8")

    journal_payload = [
        {
            "record_type": "signal",
            "symbol": "ETH/USDT:USDT",
            "direction": "LONG",
            "entry": 3200.0,
            "sl": 3140.0,
            "tp1": 3290.0,
            "tp2": 3350.0,
            "status": "WIN_TP2",
            "outcome_note": "TP2 target hit",
            "tradingview_url": "https://www.tradingview.com/chart/?symbol=BINANCE:ETHUSDT.P",
        },
        {
            "record_type": "near_miss",
            "symbol": "SOL/USDT:USDT",
            "status": "NEAR_MISS_ALERT",
        },
    ]
    (tmp_path / "journal.json").write_text(json.dumps(journal_payload), encoding="utf-8")

    tool = CryptoScannerTool(scanner_dir=tmp_path)
    res_latest = tool.execute(user_id=1, action="latest")
    assert res_latest["status"] == "ok"
    assert "ETH LONG" in res_latest["summary"]
    assert "BINANCE:ETHUSDT.P" in res_latest["summary"]

    res_journal = tool.execute(user_id=1, action="journal")
    assert res_journal["status"] == "ok"
    assert "100.0%" in res_journal["summary"]


def test_heartbeat_consumes_scanner_queue_and_archives(tmp_path: Path):
    qdir = tmp_path / "scanner_queue"
    qdir.mkdir(parents=True)
    event = {
        "event_type": "signal_alert",
        "timestamp_unix": 1700000000,
        "btc_regime": {"regime": "Bullish Trend", "price": 92000.0, "rsi_1h": 58.0, "rsi_4h": 60.0, "funding_rate_pct": 0.01},
        "qualified_majors": [
            {
                "ticker": "ETH",
                "direction": "LONG",
                "trigger": "Liquidity Sweep & Reclaim",
                "entry": 3200.0,
                "sl": 3140.0,
                "tp1": 3290.0,
                "tp2": 3350.0,
                "position_usdt": 100.0,
                "best_pf": 1.65,
                "tradingview_url": "https://www.tradingview.com/chart/?symbol=BINANCE:ETHUSDT.P",
            }
        ],
        "qualified_memes": [],
    }
    ev_file = qdir / "event_1700000000.json"
    ev_file.write_text(json.dumps(event), encoding="utf-8")

    sent_messages = []

    def fake_sender(chat_id: int, text: str) -> bool:
        sent_messages.append((chat_id, text))
        return True

    def fake_llm(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        assert len(prompt.split()) < 300  # compact <400 token prompt
        return "روند بیت‌کوین صعودی است؛ مدیریت ریسک و حد ضرر را رعایت کنید."

    dummy_mem = _DummyMemory(users=[{"id": 1, "username": "dana", "display_name": "Dana", "telegram_id": 123456789}])
    dummy_traces = _DummyTraces()
    brain = BrainRouter(memory_manager=dummy_mem, llm_caller=fake_llm)

    hb = CognitiveHeartbeat(
        memory_manager=dummy_mem,
        governor=object(),  # unused in consume_scanner_queue
        trace_manager=dummy_traces,
        family_board=object(),
        brain_router=brain,
        scanner_queue_dir=qdir,
        telegram_sender=fake_sender,
    )

    processed = hb.consume_scanner_queue()
    assert len(processed) == 1
    assert processed[0]["sent"] is True
    assert len(sent_messages) == 1
    assert sent_messages[0][0] == 123456789
    assert "خرید (LONG)" in sent_messages[0][1]
    assert "جمع‌آوری نقدینگی و برگشت کندل" in sent_messages[0][1]
    assert "قیمت ورود:" in sent_messages[0][1]
    assert "حد ضرر (SL):" in sent_messages[0][1]
    assert "مبلغ پیشنهادی ورود (اهرم 1x):" in sent_messages[0][1]
    assert "BINANCE:ETHUSDT.P" in sent_messages[0][1]
    assert "روند بیت‌کوین صعودی است" in sent_messages[0][1]
    assert not ev_file.exists()
    assert (qdir / "archive" / "event_1700000000.json").exists()


def test_heartbeat_skips_offline_leak_and_garbled_llm_commentary(tmp_path: Path):
    qdir = tmp_path / "scanner_queue"
    qdir.mkdir(parents=True)
    event = {
        "event_type": "signal_alert",
        "timestamp_unix": 1700000001,
        "btc_regime": {"regime": "Bearish Trend", "price": 46000.0, "funding_rate_pct": -0.002},
        "qualified_majors": [
            {
                "ticker": "LTC",
                "direction": "SHORT",
                "trigger": "High-Volume Value Pullback",
                "entry": 35.0,
                "sl": 36.05,
                "sl_distance_pct": 3.0,
                "tp1": 33.425,
                "tp2": 32.375,
                "position_usdt": 66.67,
                "best_pf": 1.55,
                "tradingview_url": "https://www.tradingview.com/chart/?symbol=BINANCE:LTCUSDT.P",
            }
        ],
        "qualified_memes": [],
    }
    (qdir / "event_1700000001.json").write_text(json.dumps(event), encoding="utf-8")

    sent_messages = []

    def fake_sender(chat_id: int, text: str) -> bool:
        sent_messages.append((chat_id, text))
        return True

    def garbled_llm(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        return "[Offline Local Fallback] System operational offline und der Markt ist gut."

    dummy_mem = _DummyMemory(users=[{"id": 1, "username": "dana", "display_name": "Dana", "telegram_id": 123456789}])
    brain = BrainRouter(memory_manager=dummy_mem, llm_caller=garbled_llm)
    hb = CognitiveHeartbeat(
        memory_manager=dummy_mem,
        governor=object(),
        trace_manager=_DummyTraces(),
        family_board=object(),
        brain_router=brain,
        scanner_queue_dir=qdir,
        telegram_sender=fake_sender,
    )

    hb.consume_scanner_queue()
    assert len(sent_messages) == 1
    msg = sent_messages[0][1]
    assert "فروش (SHORT)" in msg
    assert "برگشت از مقاومت/حمایت با حجم بالا" in msg
    assert "Offline Local Fallback" not in msg
    assert "نکته جارویس" not in msg


def test_orchestrator_compound_crypto_routing_positive_and_negative():
    from core.orchestrator import JarvisOrchestrator

    # Positive compound Finglish & Persian queries
    assert JarvisOrchestrator._detect_crypto_scanner_action("hamin alan behem bego chetori vaziyate traiding") == "latest"
    assert JarvisOrchestrator._detect_crypto_scanner_action("الان یه اسکن جدید از بازار کریپتو بگیر") == "scan_now"
    assert JarvisOrchestrator._detect_crypto_scanner_action("کارنامه سیگنالها چطور بوده") == "journal"
    assert JarvisOrchestrator._detect_crypto_scanner_action("وضعیت بازار کریپتو چطوره") == "latest"

    # Negative unrelated queries with single generic words must NOT trigger
    assert JarvisOrchestrator._detect_crypto_scanner_action("وضعیت سرور و اینترنت چطوره؟") is None
    assert JarvisOrchestrator._detect_crypto_scanner_action("این فایل رو اسکن کن") is None
    assert JarvisOrchestrator._detect_crypto_scanner_action("بازار امروز خیلی شلوغ بود") is None
    assert JarvisOrchestrator._detect_crypto_scanner_action("نتیجه امتحان چی شد؟") is None

    # System prompt contains explicit anti-hallucination & LLM tool-call rule
    sys_prompt = JarvisOrchestrator.build_system_prompt({"user": {"display_name": "Dana"}})
    assert "crypto_scanner_tool" in sys_prompt
    assert "NEVER pretend or claim that a scan was executed" in sys_prompt
