from pathlib import Path
import pytest
from config.settings import settings
from memory.memory_manager import MemoryManager
from run_daemon import JarvisDaemon, main as daemon_main
from scripts.manage_users import main as manage_users_main, upsert_family_user


@pytest.fixture(scope="module")
def memory_manager() -> MemoryManager:
    mm = MemoryManager()
    mm.initialize()
    with mm.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE username IN ('deploy_dana', 'deploy_parent');")
    return mm


def test_a_manage_users_cli_creates_and_links_telegram_id(memory_manager: MemoryManager):
    """
    Verify `scripts/manage_users.py` creates/updates a family user with persona and `telegram_id`,
    and can list registered users cleanly.
    """
    exit_code = manage_users_main(
        [
            "--username",
            "deploy_dana",
            "--name",
            "Demo Admin",
            "--telegram-id",
            "777888999",
            "--tone",
            "energetic, technical, direct",
            "--style",
            "concise architectural bullets",
            "--rule",
            "Ship tested milestones daily",
            "--list",
        ]
    )
    assert exit_code == 0

    fetched = memory_manager.get_user_by_telegram_id(777888999)
    assert fetched is not None
    assert fetched["username"] == "deploy_dana"
    assert fetched["display_name"] == "Demo Admin"
    assert fetched["telegram_id"] == 777888999
    assert fetched["persona"]["tone"] == "energetic, technical, direct"
    assert "Ship tested milestones daily" in fetched["persona"]["motivation_rules"]

    # Update existing user's telegram_id via helper
    updated = upsert_family_user(
        username="deploy_dana",
        telegram_id=777888000,
        memory_manager=memory_manager,
    )
    assert updated["telegram_id"] == 777888000


def test_b_run_daemon_single_tick_dry_run_and_systemd_artifacts(memory_manager: MemoryManager):
    """
    Verify `run_daemon.py` initializes cleanly in dry-run/single-tick mode (`--once --force-nightly`),
    touches `logs/daemon.heartbeat`, executes Heartbeat + NightlyReview via Local Ollama LLM
    (zero online API calls), and verifies deployment config files exist.
    """
    from brain.router import BrainRouter
    from core.orchestrator import JarvisOrchestrator

    online_calls: list[tuple[str, str]] = []
    local_calls: list[tuple[str, str]] = []

    def spy_online(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        online_calls.append((tier, model))
        return "online"

    def spy_local(tier: str, model: str, prompt: str, system_prompt: str | None = None) -> str:
        local_calls.append((tier, model))
        return f"[local {model}] ok"

    spy_router = BrainRouter(
        memory_manager=memory_manager,
        llm_caller=spy_online,
        local_llm_caller=spy_local,
    )
    orchestrator = JarvisOrchestrator(memory_manager=memory_manager, brain_router=spy_router)
    daemon = JarvisDaemon(orchestrator=orchestrator)
    daemon.initialize()

    cycle_summary = daemon.run_single_cycle(force_nightly=True)
    assert cycle_summary["nightly_reviews_completed"] >= 1
    assert len(online_calls) == 0, "Background daemon loops must NEVER consume online LLM credits!"
    assert len(local_calls) >= 1
    assert all(model == settings.LOCAL_MODEL for _, model in local_calls)

    heartbeat_path = Path(cycle_summary["heartbeat_file"])
    assert heartbeat_path.exists()
    assert "ALIVE" in heartbeat_path.read_text(encoding="utf-8")

    # Verify CLI `--once` entrypoint exits with code 0
    rc = daemon_main(["--once"])
    assert rc == 0

    # Verify deployment artifacts (.env.example, deploy/jarvis-core.service, deploy/tune_postgres.sql)
    base_dir = settings.BASE_DIR
    service_file = base_dir / "deploy" / "jarvis-core.service"
    sql_file = base_dir / "deploy" / "tune_postgres.sql"
    env_example = base_dir / ".env.example"

    assert service_file.exists()
    service_content = service_file.read_text(encoding="utf-8")
    assert "MemoryMax=1G" in service_content
    assert "Restart=always" in service_content
    assert "RestartSec=2" in service_content
    assert "run_daemon.py" in service_content

    assert sql_file.exists()
    sql_content = sql_file.read_text(encoding="utf-8")
    assert "shared_buffers = '512MB'" in sql_content
    assert "random_page_cost = 4.0" in sql_content

    assert env_example.exists()


@pytest.mark.asyncio
async def test_c_telegram_supervisor_retries_on_startup_timeout(monkeypatch: pytest.MonkeyPatch):
    """
    Verify that if starting Telegram polling times out on attempt 1 (e.g., VPN connecting),
    `JarvisDaemon._telegram_supervisor_loop` automatically retries with exponential backoff
    and succeeds once the connection comes up.
    """
    import run_daemon
    from run_telegram import build_ipv4_httpx_request, build_telegram_application, safe_register_bot_commands
    from telegram.error import RetryAfter

    # 1. Verify build_ipv4_httpx_request and JarvisDaemon's Telegram Application builder
    # use IPv4 AsyncHTTPTransport (local_address="0.0.0.0") and 30.0s timeouts across connect/read/write/pool
    req = build_ipv4_httpx_request()
    assert req._client._transport._pool._local_address == "0.0.0.0"
    assert req._client.timeout.connect == 30.0
    assert req._client.timeout.read == 30.0
    assert req._client.timeout.write == 30.0
    assert req._client.timeout.pool == 30.0

    real_daemon = JarvisDaemon()
    real_app = real_daemon.build_daemon_telegram_application(token="000000:TEST_DUMMY_TOKEN_ONLY")
    bot_req = real_app.bot._request[0]
    updater_req = real_app.bot._request[1]
    assert bot_req._client._transport._pool._local_address == "0.0.0.0"
    assert bot_req._client.timeout.connect == 30.0
    assert bot_req._client.timeout.read == 30.0
    assert updater_req._client._transport._pool._local_address == "0.0.0.0"
    assert updater_req._client.timeout.connect == 30.0
    assert updater_req._client.timeout.read == 30.0

    # 2. Now monkeypatch build_telegram_application to test supervisor retry loop
    attempts = 0

    class DummyUpdater:
        running = False

        async def start_polling(self, **kwargs):
            self.running = True

        async def stop(self):
            self.running = False

    class DummyTGApp:
        def __init__(self):
            self.updater = DummyUpdater()
            self.running = False

        async def initialize(self):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise TimeoutError("Simulated Telegram API startup timeout while VPN connects")

        async def start(self):
            self.running = True

        async def stop(self):
            self.running = False

        async def shutdown(self):
            pass

    monkeypatch.setattr(
        run_daemon,
        "build_telegram_application",
        lambda adapter=None, token=None: DummyTGApp(),
    )

    daemon = JarvisDaemon()
    await daemon._telegram_supervisor_loop(initial_backoff=0.05, max_backoff=0.15)

    assert attempts == 3
    assert daemon._tg_app is not None
    assert daemon._tg_app.running is True
    assert daemon._tg_app.updater.running is True
    assert daemon._commands_registered is True
    await daemon._stop_telegram_app(daemon._tg_app)

    # 3. Verify safe_register_bot_commands swallows RetryAfter (Flood control) without raising
    class RateLimitedBot:
        async def set_my_commands(self, commands):
            raise RetryAfter(42)

    class DummyAppWithBot:
        bot = RateLimitedBot()

    await safe_register_bot_commands(DummyAppWithBot())  # type: ignore[arg-type]



