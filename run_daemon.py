import argparse
import asyncio
from datetime import date, datetime, timezone
import os
from pathlib import Path
import signal
import socket
from typing import Any
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

from adapters.telegram_adapter import TelegramAdapter
from config.settings import settings
from core.logger import jarvis_logger
from core.orchestrator import JarvisOrchestrator
from iot.pattern_discovery import PatternDiscoveryEngine
from proactive.heartbeat import CognitiveHeartbeat
from proactive.nightly_review import NightlyReviewer
from run_telegram import build_telegram_application, safe_register_bot_commands
from telegram.error import RetryAfter


def sd_notify(state: str) -> bool:
    """Sends a notification string (e.g., READY=1, WATCHDOG=1, STOPPING=1) to systemd if NOTIFY_SOCKET is set."""
    notify_socket = os.environ.get("NOTIFY_SOCKET")
    if not notify_socket:
        return False
    if notify_socket.startswith("@"):
        notify_socket = "\0" + notify_socket[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(notify_socket)
            sock.sendall(state.encode("utf-8"))
        return True
    except OSError:
        return False


class JarvisDaemon:
    """
    Unified 24/7 Jarvis Background Daemon:
    1. Cognitive Heartbeat loop: calls `heartbeat.run_tick()` every 60 seconds.
    2. Nightly Review scheduler: runs `NightlyReviewer.run_for_user(uid)` for all registered
       users once per day at `02:30` local time (tracking `last_nightly_run_date` to avoid duplicates).
    3. Telegram Bot Bridge: starts async polling if `TELEGRAM_BOT_TOKEN` is set in `.env`
       (otherwise logs a warning and keeps cognitive loops running).
    4. Watchdog & Liveness: touches `logs/daemon.heartbeat` on every cycle and notifies systemd (`sd_notify`).
    """

    def __init__(
        self,
        orchestrator: JarvisOrchestrator | None = None,
        heartbeat_interval_seconds: int = 60,
        nightly_hour: int = 2,
        nightly_minute: int = 30,
        enable_api: bool = False,
    ):
        self.orchestrator = orchestrator or JarvisOrchestrator()
        self.memory = self.orchestrator.memory
        self.brain = self.orchestrator.brain
        self.pattern_engine = PatternDiscoveryEngine(
            db_manager=self.memory.db,
            brain_router=self.brain,
        )
        self.heartbeat = CognitiveHeartbeat(
            memory_manager=self.memory,
            brain_router=self.brain,
            pattern_engine=self.pattern_engine,
        )
        self.nightly_reviewer = NightlyReviewer(
            memory_manager=self.memory,
            brain_router=self.brain,
        )
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.nightly_hour = nightly_hour
        self.nightly_minute = nightly_minute
        self.enable_api = enable_api
        self.last_nightly_run_date: date | None = None
        self.heartbeat_file: Path = settings.LOG_DIR / "daemon.heartbeat"
        self._stop_event = asyncio.Event()
        self._tg_app: Any = None
        self._commands_registered: bool = False
        self._api_server: Any = None

    def initialize(self) -> None:
        settings.LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.memory.initialize()
        self.touch_heartbeat_file()
        jarvis_logger.info("JarvisDaemon initialized database and liveness heartbeat file")

    def touch_heartbeat_file(self, now: datetime | None = None) -> Path:
        ts = (now or datetime.now(timezone.utc)).isoformat()
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)
        self.heartbeat_file.write_text(f"ALIVE {ts}\n", encoding="utf-8")
        sd_notify("WATCHDOG=1")
        return self.heartbeat_file

    def should_run_nightly_review(self, local_now: datetime) -> bool:
        if self.last_nightly_run_date == local_now.date():
            return False
        if (local_now.hour, local_now.minute) >= (self.nightly_hour, self.nightly_minute):
            # Only trigger within the 02:30..02:59 window so mid-day restarts don't unexpectedly run nightly review
            if local_now.hour == self.nightly_hour:
                return True
        return False

    def run_single_cycle(
        self,
        now: datetime | None = None,
        force_nightly: bool = False,
    ) -> dict[str, Any]:
        """
        Executes a single deterministic daemon cycle:
        - Touches `logs/daemon.heartbeat`
        - Runs `CognitiveHeartbeat.run_tick()`
        - Checks if `02:30` local time has arrived (or `force_nightly=True`) and runs `NightlyReviewer`
          for all registered users once per calendar day.
        """
        utc_now = now or datetime.now(timezone.utc)
        local_now = utc_now.astimezone()
        self.touch_heartbeat_file(now=utc_now)

        triggered_wakeups: list[dict[str, Any]] = []
        nightly_results: list[dict[str, Any]] = []

        try:
            triggered_wakeups = self.heartbeat.run_tick(
                now=utc_now,
                task_type="cognitive_heartbeat",
            )
        except Exception as exc:
            jarvis_logger.bind(error=str(exc)).error("Transient error in CognitiveHeartbeat.run_tick()")

        if force_nightly or self.should_run_nightly_review(local_now):
            try:
                users = self.memory.list_users()
                for u in users:
                    res = self.nightly_reviewer.run_for_user(
                        user_id=u["id"],
                        now=utc_now,
                        task_type="nightly_review",
                    )
                    nightly_results.append(res)
                self.last_nightly_run_date = local_now.date()
                jarvis_logger.bind(
                    run_date=str(self.last_nightly_run_date),
                    users_reviewed=len(nightly_results),
                ).info("JarvisDaemon completed daily 02:30 Nightly Review across all users")
            except Exception as exc:
                jarvis_logger.bind(error=str(exc)).error("Transient error in NightlyReviewer scheduler")

        return {
            "timestamp": utc_now.isoformat(),
            "heartbeat_file": str(self.heartbeat_file),
            "wakeups_triggered": len(triggered_wakeups),
            "nightly_reviews_completed": len(nightly_results),
        }

    def request_shutdown(self) -> None:
        jarvis_logger.info("Shutdown signal received; stopping JarvisDaemon gracefully...")
        sd_notify("STOPPING=1")
        self._stop_event.set()

    async def _cognitive_loop(self) -> None:
        jarvis_logger.info(
            f"Starting Cognitive Heartbeat loop (interval={self.heartbeat_interval_seconds}s, "
            f"nightly_review={self.nightly_hour:02d}:{self.nightly_minute:02d})"
        )
        while not self._stop_event.is_set():
            await asyncio.to_thread(self.run_single_cycle)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.heartbeat_interval_seconds)
            except asyncio.TimeoutError:
                continue

    async def _stop_telegram_app(self, tg_app: Any) -> None:
        if tg_app is None:
            return
        try:
            if getattr(tg_app, "updater", None) and tg_app.updater.running:
                await tg_app.updater.stop()
            if getattr(tg_app, "running", False):
                await tg_app.stop()
            await tg_app.shutdown()
            jarvis_logger.info("Telegram Bot Bridge stopped cleanly")
        except Exception as exc:
            jarvis_logger.bind(error=str(exc)).warning("Error while stopping Telegram application")

    def build_daemon_telegram_application(self, token: str | None = None) -> Any:
        """Builds the daemon's Telegram Application using the shared IPv4 HTTPXRequest helper."""
        adapter = TelegramAdapter(orchestrator=self.orchestrator)
        return build_telegram_application(adapter=adapter, token=token)

    async def _telegram_supervisor_loop(
        self,
        initial_backoff: float = 15.0,
        max_backoff: float = 60.0,
    ) -> None:
        """
        Starts Telegram Bot polling and automatically retries in the background with
        exponential backoff (15s -> 30s -> 60s) if `api.telegram.org` is temporarily unreachable
        or times out during startup.
        """
        backoff = initial_backoff
        attempt = 0

        while not self._stop_event.is_set():
            attempt += 1
            tg_app = None
            try:
                tg_app = self.build_daemon_telegram_application()
                await tg_app.initialize()
                await tg_app.start()
                if tg_app.updater:
                    await tg_app.updater.start_polling(
                        drop_pending_updates=True,
                        bootstrap_retries=0,
                    )
                if not self._commands_registered:
                    await safe_register_bot_commands(tg_app)
                    self._commands_registered = True
                self._tg_app = tg_app
                jarvis_logger.bind(attempt=attempt).info(
                    "Telegram Bot Bridge polling started in 24/7 daemon"
                )
                return
            except Exception as exc:
                if tg_app is not None:
                    await self._stop_telegram_app(tg_app)

                wait_seconds = backoff
                if isinstance(exc, RetryAfter) or hasattr(exc, "retry_after"):
                    retry_after_val = float(getattr(exc, "retry_after", 0) or 0)
                    wait_seconds = max(backoff, retry_after_val + 2.0)

                jarvis_logger.bind(
                    attempt=attempt,
                    retry_in_seconds=wait_seconds,
                    error=str(exc),
                ).warning(
                    f"Failed to start Telegram Bot polling (attempt {attempt}); "
                    f"retrying automatically in {wait_seconds:.0f}s..."
                )
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=wait_seconds)
                    return
                except asyncio.TimeoutError:
                    backoff = min(backoff * 2.0, max_backoff)

    def build_daemon_asgi_app(self) -> Any:
        """Build the FastAPI + Socket.IO ASGI app bound to this daemon's orchestrator."""
        from api.server import create_asgi_app

        return create_asgi_app(orchestrator=self.orchestrator)

    async def _run_api_server(self) -> None:
        import uvicorn

        asgi_app = self.build_daemon_asgi_app()
        config = uvicorn.Config(
            asgi_app,
            host=settings.API_HOST,
            port=settings.API_PORT,
            log_level=settings.LOG_LEVEL.lower(),
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._api_server = server
        jarvis_logger.bind(host=settings.API_HOST, port=settings.API_PORT).info(
            "Starting FastAPI + Socket.IO server inside JarvisDaemon"
        )
        await server.serve()

    async def run_forever(self) -> None:
        self.initialize()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.request_shutdown)
            except NotImplementedError:
                pass

        sd_notify("READY=1")
        tg_task: asyncio.Task[None] | None = None
        api_task: asyncio.Task[None] | None = None

        if self.enable_api:
            api_task = asyncio.create_task(self._run_api_server())

        if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_BOT_TOKEN.strip():
            tg_task = asyncio.create_task(self._telegram_supervisor_loop())
        else:
            jarvis_logger.warning(
                "TELEGRAM_BOT_TOKEN is empty; running Cognitive Heartbeat & Nightly Review loops without Telegram polling"
            )

        try:
            await self._cognitive_loop()
        finally:
            if self._api_server is not None:
                self._api_server.should_exit = True
            if api_task is not None and not api_task.done():
                try:
                    await asyncio.wait_for(api_task, timeout=5.0)
                except asyncio.TimeoutError:
                    api_task.cancel()
                    try:
                        await api_task
                    except asyncio.CancelledError:
                        pass
            if tg_task is not None and not tg_task.done():
                tg_task.cancel()
                try:
                    await tg_task
                except asyncio.CancelledError:
                    pass
            if self._tg_app is not None:
                await self._stop_telegram_app(self._tg_app)
                self._tg_app = None
            jarvis_logger.info("JarvisDaemon shutdown complete")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis 24/7 Autonomous AI Agent OS Daemon")
    parser.add_argument(
        "--once",
        "--dry-run",
        dest="once",
        action="store_true",
        help="Initialize DB, run a single heartbeat/nightly cycle, touch liveness file, and exit cleanly.",
    )
    parser.add_argument(
        "--force-nightly",
        action="store_true",
        help="Force NightlyReviewer execution during --once mode.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=60,
        help="Heartbeat tick interval in seconds (default: 60).",
    )
    parser.add_argument(
        "--with-api",
        action="store_true",
        help="Also run the FastAPI + Socket.IO server alongside the daemon loops.",
    )
    args = parser.parse_args(argv)

    daemon = JarvisDaemon(
        heartbeat_interval_seconds=args.interval,
        enable_api=args.with_api,
    )
    daemon.initialize()

    if args.once:
        summary = daemon.run_single_cycle(force_nightly=args.force_nightly)
        jarvis_logger.bind(**summary).info("Completed single-tick daemon dry-run")
        return 0

    asyncio.run(daemon.run_forever())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
