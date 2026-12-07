"""Green-light Jarvis tool for querying and triggering the external Crypto Futures Market Scanner."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import asyncio
import concurrent.futures
import json
import os
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

from config.settings import settings
from core.guardrails import SafetyLevel
from core.logger import jarvis_logger
from tools.base import BaseTool

DEFAULT_SCANNER_DIR = Path(os.environ.get("CRYPTO_SCANNER_DIR", str(settings.CRYPTO_SCANNER_DIR)))


def _to_tehran_str(iso_or_ms: Any) -> str:
    """Format an ISO UTC string or epoch ms into Asia/Tehran (IRST) timestamp."""
    dt_utc: datetime | None = None
    if isinstance(iso_or_ms, (int, float)) and iso_or_ms > 0:
        dt_utc = datetime.fromtimestamp(float(iso_or_ms) / 1000.0, tz=timezone.utc)
    elif isinstance(iso_or_ms, str) and iso_or_ms.strip():
        raw = iso_or_ms.strip()
        if "IRST" in raw:
            return raw
        try:
            dt_utc = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
    if dt_utc is None:
        dt_utc = datetime.now(timezone.utc)
    if ZoneInfo is not None:
        try:
            return dt_utc.astimezone(ZoneInfo("Asia/Tehran")).strftime("%Y-%m-%d %H:%M IRST")
        except Exception:
            pass
    return dt_utc.astimezone(timezone(timedelta(hours=3, minutes=30))).strftime("%Y-%m-%d %H:%M IRST")


def _fmt_price(val: Any) -> str:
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


def _ticker(symbol: str) -> str:
    return symbol.split("/")[0].replace(":USDT", "").upper()


async def _run_scanner_subprocess(
    python_bin: Path,
    scanner_script: Path,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Run scanner.py asynchronously via asyncio.create_subprocess_exec with timeout."""
    proc = await asyncio.create_subprocess_exec(
        str(python_bin),
        str(scanner_script),
        cwd=str(scanner_script.parent),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass
        return {
            "success": False,
            "returncode": -1,
            "error": f"Scanner timed out after {timeout_seconds}s.",
            "stdout": "",
            "stderr": "",
        }

    return {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout_b.decode("utf-8", errors="replace")[-1200:],
        "stderr": stderr_b.decode("utf-8", errors="replace")[-800:],
    }


def _run_coro_sync(coro: Any) -> Any:
    """Safely run an async coroutine whether or not an event loop is already active."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class CryptoScannerTool(BaseTool):
    """
    Green-light tool (no RED-light approval needed) to inspect the isolated
    Binance USDT-M Crypto Futures Market Scanner:
      - action='latest': reads latest_signal.json (BTC regime, active setups, near-misses)
      - action='journal': reads journal.json (win rate, wins, losses, open/recent trades)
      - action='scan_now': runs scanner.py on demand and returns the fresh summary
    """

    name = "crypto_scanner_tool"
    description = (
        "Green-light crypto futures scanner tool for Persian and Finglish trading queries. "
        "Use action='latest' for current BTC regime, market status, and active signals; "
        "action='scan_now' to run a fresh live Binance USDM scan immediately; "
        "action='journal' to check historical win rate, wins/losses, open trades, and last 5 logged signals."
    )
    safety_level = SafetyLevel.GREEN

    def __init__(self, scanner_dir: Path | str | None = None) -> None:
        self.scanner_dir = Path(scanner_dir) if scanner_dir is not None else DEFAULT_SCANNER_DIR

    @property
    def latest_signal_path(self) -> Path:
        return self.scanner_dir / "latest_signal.json"

    @property
    def journal_path(self) -> Path:
        return self.scanner_dir / "journal.json"

    @property
    def python_bin(self) -> Path:
        linux_bin = self.scanner_dir / ".venv" / "bin" / "python"
        if linux_bin.exists():
            return linux_bin
        win_bin = self.scanner_dir / ".venv" / "Scripts" / "python.exe"
        return win_bin if win_bin.exists() else linux_bin

    @property
    def scanner_script(self) -> Path:
        return self.scanner_dir / "scanner.py"

    def _read_json(self, path: Path) -> Any:
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def format_latest_summary(self, data: dict[str, Any], header: str | None = None) -> str:
        btc = data.get("btc_regime") or {}
        b = btc.get("base") or {}
        h = btc.get("higher") or {}
        sc = data.get("scorecard") or {}
        majors = data.get("qualified_majors") or []
        memes = data.get("qualified_memes") or []
        near_misses = data.get("near_misses") or []
        irst_time = _to_tehran_str(data.get("generated_at_tehran") or data.get("generated_at_utc"))

        title = header or f"📊 گزارش آخرین اسکن ساعتی بازار کریپتو ({irst_time})"
        lines = [
            title,
            f"• رژیم بیت‌کوین: {btc.get('regime', 'N/A')} | قیمت: ${_fmt_price(b.get('close'))}",
            f"• RSI(1h): {b.get('rsi14', 'N/A')} | RSI(4h): {h.get('rsi14', 'N/A')} | فاندینگ: {float(btc.get('funding_rate_pct') or 0.0):+.4f}%",
        ]
        if btc.get("funding_warning"):
            lines.append(f"⚠️ {btc['funding_warning']}")

        if data.get("choppy_blocked"):
            lines.append("• وضعیت سیگنال‌ها: بازار در حالت Choppy (رنج و پرریسک) است — بدون ورود (۰ سیگنال).")
        elif majors or memes:
            lines.append("")
            lines.append(f"🔥 سیگنال‌های تاییدشده ({len(majors) + len(memes)}):")
            for s in majors + memes:
                pos = (s.get("position_size") or {}).get("position_usdt", s.get("position_usdt", 0))
                lines.append(
                    f"• {_ticker(s['symbol'])} {s['direction']} ({s.get('trigger', '')})\n"
                    f"  Entry: {_fmt_price(s.get('entry'))} | SL: {_fmt_price(s.get('sl'))} | "
                    f"TP1: {_fmt_price(s.get('tp1'))} | TP2: {_fmt_price(s.get('tp2'))} | "
                    f"Size: ${float(pos or 0):.2f}\n"
                    f"  {s.get('tradingview_url', '')}"
                )
        else:
            lines.append("• سیگنال قطعی (Track A / Track B): موردی یافت نشد.")

        if near_misses:
            lines.append("")
            lines.append(f"👀 نزدیک به سیگنال (Near-Miss PF 1.15–1.30: {len(near_misses)}):")
            for nm in near_misses[:3]:
                pos = (nm.get("position_size") or {}).get("position_usdt", nm.get("position_usdt", 0))
                lines.append(
                    f"• {_ticker(nm['symbol'])} {nm['direction']} (PF {nm.get('best_profit_factor', nm.get('best_pf', 0)):.2f}, {nm.get('trades', 0)}t)\n"
                    f"  Entry: {_fmt_price(nm.get('entry'))} | SL: {_fmt_price(nm.get('sl'))} | "
                    f"TP1: {_fmt_price(nm.get('tp1'))} | TP2: {_fmt_price(nm.get('tp2'))} | "
                    f"Size: ${float(pos or 0):.2f}\n"
                    f"  {nm.get('tradingview_url', '')}"
                )

        wr = f"{sc['win_rate']:.1f}%" if sc.get("win_rate") is not None else "N/A"
        lines.append("")
        lines.append(
            f"📈 ژورنال: Win Rate {wr} | برد: {sc.get('wins', 0)} | باخت: {sc.get('losses', 0)} | باز: {sc.get('open', 0)}"
        )
        return "\n".join(lines)

    def format_journal_summary(self, entries: list[dict[str, Any]]) -> str:
        trades = [
            e for e in entries
            if e.get("record_type", "signal") == "signal"
            and e.get("status") in {"WIN_TP2", "WIN_TP1", "LOSS", "OPEN"}
        ]
        wins_tp2 = sum(1 for e in trades if e.get("status") == "WIN_TP2")
        wins_tp1 = sum(1 for e in trades if e.get("status") == "WIN_TP1")
        wins = wins_tp2 + wins_tp1
        losses = sum(1 for e in trades if e.get("status") == "LOSS")
        open_trades = [e for e in trades if e.get("status") == "OPEN"]
        closed = wins + losses
        wr = f"{(wins / closed * 100.0):.1f}%" if closed > 0 else "N/A (هنوز معامله بسته‌ای ثبت نشده)"
        now_irst = _to_tehran_str(None)

        lines = [
            f"📒 کارنامه و ژورنال سیگنال‌های کریپتو ({now_irst})",
            f"• نرخ برد (Win Rate): {wr}",
            f"• برد: {wins} (TP2: {wins_tp2} / TP1: {wins_tp1}) | باخت: {losses} | معاملات باز: {len(open_trades)}",
            f"• کل سیگنال‌های ثبت‌شده: {len(trades)}",
        ]
        if trades:
            lines.append("")
            lines.append("🕒 ۵ سیگنال آخر ثبت‌شده:")
            for t in trades[-5:][::-1]:
                t_irst = _to_tehran_str(t.get("timestamp_ms") or t.get("logged_at"))
                lines.append(
                    f"• {_ticker(t['symbol'])} {t['direction']} [{t.get('status')}] ({t_irst}) | "
                    f"Entry {_fmt_price(t.get('entry'))} | SL {_fmt_price(t.get('sl'))} | TP2 {_fmt_price(t.get('tp2'))}\n"
                    f"  {t.get('tradingview_url', '')}"
                )
        return "\n".join(lines)

    async def execute_async(
        self,
        user_id: int,
        action: str = "latest",
        timeout_seconds: int = 180,
        **kwargs: Any,
    ) -> dict[str, Any]:
        act = (action or "latest").strip().lower()
        jarvis_logger.bind(user_id=user_id, tool=self.name, action=act).info(
            "Executing CryptoScannerTool"
        )

        if act in {"scan", "scan_now", "run", "run_scan", "refresh"}:
            if not self.scanner_script.exists():
                return {
                    "status": "error",
                    "safety_level": self.safety_level.value,
                    "action": "scan_now",
                    "summary": f"اسکریپت اسکنر در مسیر {self.scanner_script} پیدا نشد.",
                }
            run_res = await _run_scanner_subprocess(
                python_bin=self.python_bin,
                scanner_script=self.scanner_script,
                timeout_seconds=timeout_seconds,
            )
            if not run_res["success"]:
                err_msg = run_res.get("error") or run_res.get("stderr") or "Unknown error"
                return {
                    "status": "error",
                    "safety_level": self.safety_level.value,
                    "action": "scan_now",
                    "run_result": run_res,
                    "summary": f"اجرای اسکن زنده ناموفق بود:\n{err_msg[:400]}",
                }
            data = self._read_json(self.latest_signal_path)
            if not data:
                return {
                    "status": "ok",
                    "safety_level": self.safety_level.value,
                    "action": "scan_now",
                    "run_result": run_res,
                    "summary": "اسکن با موفقیت انجام شد اما فایل latest_signal.json یافت نشد.",
                }
            fresh_irst = _to_tehran_str(data.get("generated_at_tehran") or data.get("generated_at_utc"))
            return {
                "status": "ok",
                "safety_level": self.safety_level.value,
                "action": "scan_now",
                "data": data,
                "summary": self.format_latest_summary(
                    data,
                    header=f"✅ اسکن زنده جدید انجام شد ({fresh_irst})",
                ),
            }

        if act in {"journal", "scorecard", "winrate", "history", "trades"}:
            entries = self._read_json(self.journal_path)
            if entries is None:
                return {
                    "status": "ok",
                    "safety_level": self.safety_level.value,
                    "action": "journal",
                    "entries": [],
                    "summary": "هنوز فایل journal.json ایجاد نشده است.",
                }
            return {
                "status": "ok",
                "safety_level": self.safety_level.value,
                "action": "journal",
                "entries": entries,
                "summary": self.format_journal_summary(entries),
            }

        # Default: latest
        data = self._read_json(self.latest_signal_path)
        if not data:
            return {
                "status": "ok",
                "safety_level": self.safety_level.value,
                "action": "latest",
                "data": None,
                "summary": "هنوز خروجی latest_signal.json ثبت نشده است. می‌توانید بگویید «الان بازار کریپتو رو اسکن کن».",
            }
        return {
            "status": "ok",
            "safety_level": self.safety_level.value,
            "action": "latest",
            "data": data,
            "summary": self.format_latest_summary(data),
        }

    def execute(
        self,
        user_id: int,
        action: str = "latest",
        timeout_seconds: int = 180,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return _run_coro_sync(
            self.execute_async(
                user_id=user_id,
                action=action,
                timeout_seconds=timeout_seconds,
                **kwargs,
            )
        )
