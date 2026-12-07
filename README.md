# Jarvis — Personal & Household Autonomous AI Agent OS

**Jarvis** is a self-hosted, multi-user autonomous AI agent operating system built for low-footprint Linux servers (4GB RAM). It combines strict per-user memory and filesystem isolation, hybrid Online + Local Ollama LLM routing, proactive cognitive scheduling, privacy-preserving inter-agent family coordination, and local-first smart home IoT control.

---

## Key Architectural Highlights

- **Strict Multi-User 3-Layer Memory & Workspace Isolation (`memory/`, `core/isolation.py`):**
  - **Layer 1 (Working Memory):** Thread-safe, TTL-backed in-RAM context cache per `user_id` (`active_context`, `todays_focus`, `recent_state`).
  - **Layer 2 (Structured Store):** PostgreSQL tables strictly scoped by `user_id` (`users`, `tasks`, `user_skills`, `wakeups`, `approval_requests`, `thought_traces`, `proactive_messages`).
  - **Layer 3 (Semantic Vector Memory):** `pgvector` (`vector(384)`) cosine similarity retrieval with nightly **Smart Forgetting** (prunes old low-importance items while preserving high-value long-term memories).
  - **Filesystem Sandbox:** Every user gets an isolated `workspaces/<user_id>/` sandbox with `Path.resolve()` traversal protection.

- **Hybrid Online + Local Ollama Routing (`brain/router.py`, `core/brain_router.py`):**
  - **Human-Facing & Analytical Tasks** (`chat`, `telegram`, `cli`, `handshake`, `briefing`, complex tool orchestration) route exclusively to Online LLMs (`FAST_MODEL` / `DEEP_MODEL`), falling back to `LOCAL_MODEL` only during `OFFLINE_MODE=True` or network outages.
  - **Routine Background Loops** (`cognitive_heartbeat`, `nightly_review`, `memory_summarization`, `routine_classification`) route directly to local **Ollama** (`qwen2.5:1.5b` at `http://127.0.0.1:11434/v1`) — consuming **zero** online API credits.

- **Green-Light / Red-Light Security Guardrails & Self-Correction (`core/guardrails.py`, `brain/self_correction.py`):**
  - **GREEN Actions** (read-only queries, tasks, workspace file edits, sandboxed script execution) run autonomously.
  - **RED Actions** (privileged commands, destructive deletions, outside-sandbox paths, outbound transfers) are intercepted and persisted as pending `ApprovalRequest`s with inline approve/reject ownership verification.
  - **Self-Correction Loop:** Sandboxed Python scripts automatically catch `stderr` tracebacks and retry up to 3 times via the Deep Tier fixer.
  - **Anti-Bloat Skill Library (`skills/`):** Candidate scripts promote to permanent `active` skills only after 3 repetitions (or explicit priority) and auto-archive after 30 days of inactivity.

- **Proactive Cognitive Engine & X-Ray Mind (`proactive/`, `core/thought_trace.py`):**
  - **Cognitive Heartbeat & Self-Wakeup (`wakeup_tool`):** Persistent autonomous wakeups and persona-aware briefings.
  - **Anti-Spam Governor:** Enforces Focus/DND mode and hourly proactive rate caps, queuing non-urgent notifications cleanly until DND is lifted.
  - **X-Ray Mind (`/trace`):** Structured decision audit log explaining why Jarvis triggered any proactive action.

- **Inter-Agent Family Protocol (`family/`):**
  - **Shared Family Board (`SharedFamilyBoard`):** Shared household events, shopping lists, announcements, and presence state integrated into morning briefings.
  - **Agent Handshake (`AgentHandshakeManager`):** Controlled cross-user coordination adapted to each recipient's persona and DND state with **zero** cross-access to private memories, tasks, or files.

- **Autonomous Pattern Discovery, Smart Home IoT & Interactive 2D Floorplan PWA (`iot/`, `api/`, `web/`, `tablet-bridge/`):**
  - `iot/`: Local-LAN QuixHome/Tuya driver, passive Wi-Fi TV/presence state monitor, and autonomous household routine pattern discovery engine.
  - `api/`: FastAPI + Socket.IO web, auth, and real-time telemetry layer.
  - `web/`: Progressive Web App with an interactive 2D home floorplan, approval inbox, and `/trace` inspector.
  - `tablet-bridge/`: Android background `NotificationListenerService` bridge for LAN event forwarding.

---

## Repository Layout

```text
jarvis/
├── adapters/          # Channel bridges (Interactive Rich CLI, Telegram Bot Bridge)
├── api/               # FastAPI + Socket.IO web & authentication layer
├── brain/             # Hybrid Online/Local BrainRouter, LocalFallbackEngine, Self-Correction
├── config/            # Pydantic environment settings (`.env` loader)
├── core/              # Orchestrator, Guardrails, Workspace Isolation, ThoughtTrace, Logger
├── deploy/            # systemd service template & 4GB RAM PostgreSQL tuning SQL
├── family/            # SharedFamilyBoard & privacy-preserving AgentHandshake protocol
├── iot/               # Local LAN IoT drivers (Tuya/QuixHome), TV monitor, pattern discovery
├── memory/            # 3-Layer Memory (Working RAM, PostgreSQL, pgvector)
├── multimodal/        # Cloud-first + local-fallback STT, Vision/PDF, and TTS processor
├── proactive/         # CognitiveHeartbeat, NightlyReviewer, AntiSpamGovernor
├── scripts/           # Family user & Telegram ID management CLI
├── skills/            # Per-user skill library with 3-repeat & 30-day anti-bloat rules
├── tablet-bridge/     # Android NotificationListener LAN bridge
├── tests/             # End-to-end verification suite + automated security hygiene gate
├── tools/             # Auto-discovered plug-and-play BaseTool plugins
├── web/               # Progressive Web App (2D floorplan & family dashboard)
├── run_cli.py         # Interactive CLI entrypoint
├── run_daemon.py      # 24/7 unified background daemon (Heartbeat + Nightly + Telegram)
└── run_telegram.py    # IPv4-hardened Telegram bot bridge builder
```

---

## Quickstart (Ubuntu / Linux Server)

1. **Configure Environment Variables:**
   ```bash
   cp .env.example .env
   # Edit .env with your PostgreSQL password, LLM_API_KEY, and optional TELEGRAM_BOT_TOKEN
   ```

2. **Create Virtual Environment & Install Dependencies:**
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```

3. **Register Users & Run Verification Suite:**
   ```bash
   .venv/bin/python3 scripts/manage_users.py --username admin --name "Admin" --list
   .venv/bin/pytest -v
   ```

4. **Run 24/7 via `systemd`:**
   - Update `YOUR_LINUX_USER` in `deploy/jarvis-core.service`, copy to `/etc/systemd/system/jarvis-core.service`, and enable:
     ```bash
     sudo systemctl daemon-reload
     sudo systemctl enable --now jarvis-core.service
     ```
   - Optional 4GB RAM PostgreSQL tuning:
     ```bash
     sudo -u postgres psql -f deploy/tune_postgres.sql
     ```

---

## Security & GitHub Hygiene

- Secrets (`.env`, `*.key`, `*.pem`), local databases (`*.db`, `*.sqlite*`), runtime state (`data/`, `logs/`, `uploads/`, `workspaces/`), and frontend build outputs (`web/node_modules/`, `web/dist/`) are strictly ignored via `.gitignore` and excluded from sync in `deploy.ps1`.
- `tests/test_security_hygiene.py` runs on every `pytest` invocation to block accidental commits of API keys, Telegram tokens, private keys, or hardcoded database credentials.
