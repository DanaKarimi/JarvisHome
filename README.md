# Jarvis — Personal & Household Autonomous AI Agent OS

**Jarvis** is a self-hosted, multi-user autonomous AI agent operating system engineered for low-footprint Linux servers (4GB RAM). It combines strict per-user memory and filesystem isolation, hybrid Online + Local Ollama LLM routing, proactive cognitive scheduling, privacy-preserving family coordination, local-first smart home IoT control, an Android notification bridge, and a single-origin Progressive Web App (PWA) featuring an interactive 2D Home Radar.

---

## Architecture Overview

- **Strict Multi-User 3-Layer Memory & Workspace Isolation (`memory/`, `core/isolation.py`):**
  - **Layer 1 (Working Memory):** Thread-safe, TTL-backed in-RAM context cache per `user_id` (`active_context`, `todays_focus`, `recent_state`).
  - **Layer 2 (Structured Store):** PostgreSQL tables strictly scoped by `user_id` (`users`, `tasks`, `user_skills`, `wakeups`, `approval_requests`, `thought_traces`, `proactive_messages`).
  - **Layer 3 (Semantic Vector Memory):** `pgvector` (`vector(384)`) cosine similarity retrieval with nightly **Smart Forgetting**.
  - **Filesystem Sandbox:** Every user receives an isolated `workspaces/<user_id>/` directory with `Path.resolve()` traversal protection.

- **Hybrid Online + Local Ollama Routing (`brain/router.py`):**
  - **Human-Facing & Analytical Tasks** (`chat`, `web`, `telegram`, `cli`, `handshake`, `briefing`, complex tool orchestration) route to Online LLMs (`FAST_MODEL` / `DEEP_MODEL`), falling back to local Ollama only when `OFFLINE_MODE=True` or during outages.
  - **Routine Background Loops** (`cognitive_heartbeat`, `nightly_review`, `memory_summarization`, `routine_classification`) route directly to local **Ollama** (`qwen2.5:1.5b` at `http://127.0.0.1:11434/v1`) — consuming **zero** online API credits.

- **Security Model & Guardrails (`core/guardrails.py`, `api/auth.py`):**
  - **Green-Light / Red-Light Execution:** Safe reads, tasks, and workspace edits auto-execute (`GREEN`); privileged commands, destructive paths, and smart lock actuations pause as pending `ApprovalRequest`s (`RED`) requiring explicit owner approval.
  - **JWT + bcrypt Auth & Role Separation:** First registered web user bootstraps as `admin`; subsequent registrations require admin approval (`member` / `kiosk` / `admin`). `kiosk` accounts can view only non-sensitive Ambient Standby snapshots and read-only Radar.
  - **Single-Origin Serving & Hardened SPA Fallback:** FastAPI serves `web/dist` at `/` with path-traversal blocking (`403`), `/api/` and `/socket.io/` isolation (`404`), and a minimal unauthenticated `GET /api/health` returning `{"status": "ok"}`.
  - **Automated Secret & Hygiene Gate:** `tests/test_security_hygiene.py` blocks accidental commits of keys, tokens, `.env`, `uploads/`, `web/dist/`, `*.tsbuildinfo`, `*.apk`, `*.jks`, `*.keystore`, and `local.properties`.

- **Smart Home IoT, Pattern Discovery & Single-Origin PWA (`iot/`, `api/`, `web/`, `tablet-bridge/`):**
  - Local LAN QuixHome/Tuya driver (`tinytuya`), brand-agnostic Wi-Fi TV port monitor, extensible `presence_hook`, per-device `observe_only` protection, local Ollama pattern mining into `learned_routines`, and off-hours lock anomaly detection.
  - Unified React + TypeScript + Vite + Tailwind PWA with **Live Home Radar**, **Interactive 2D Floorplan Studio** (with Photo/Sketch-to-2D extraction), **Voice-Ready Chat** (`VoiceTransport` abstraction for future full-duplex Live audio), **Learned Routines Feed**, **Shared Family Board & Agent-to-Agent Relay**, **Admin Panel**, and **Ambient Tablet Kiosk Mode**.
  - Privacy-first Android `NotificationListenerService` companion app with empty default opt-in package allowlist, 3s deduplication, Keystore-backed token storage, and offline WorkManager retry queue.

---

## Repository Map

```text
jarvis/
├── adapters/          # Interactive Rich CLI & IPv4-hardened Telegram Bot Bridge
├── api/               # FastAPI + async Socket.IO REST, Auth, IoT, Floorplan, Family & SPA serving
├── brain/             # Hybrid Online/Local BrainRouter, LocalFallbackEngine, Self-Correction loop
├── config/            # Pydantic environment settings (`.env` loader)
├── core/              # Orchestrator, Guardrails, Workspace Isolation, ThoughtTrace, Logger
├── deploy/            # systemd unit, Dockerfile, docker-compose, proxy examples, sync_web.ps1, checklist
├── family/            # SharedFamilyBoard & privacy-preserving AgentHandshake protocol
├── iot/               # Tuya/QuixHome LAN driver, Wi-Fi TV monitor, pattern discovery, anomaly guard
├── memory/            # 3-Layer Memory (Working RAM, PostgreSQL, pgvector) & floorplan persistence
├── multimodal/        # Cloud-first + local-fallback STT, Vision floorplan extraction, PDF/Doc, TTS
├── proactive/         # CognitiveHeartbeat, NightlyReviewer, AntiSpamGovernor (DND + rate caps)
├── scripts/           # Family user & Telegram ID management CLI
├── skills/            # Per-user skill library with 3-repeat & 30-day anti-bloat rules
├── tablet-bridge/     # Kotlin Android NotificationListenerService bridge (see tablet-bridge/README.md)
├── tests/             # End-to-end Phase 1–5 verification suite + security hygiene gate
├── tools/             # Auto-discovered plug-and-play BaseTool plugins
├── web/               # React + TypeScript + Vite + Tailwind PWA (builds to web/dist)
├── deploy.ps1         # Sync backend & source files to remote Linux server (excludes secrets/builds)
├── run_cli.py         # Interactive CLI entrypoint
├── run_daemon.py      # 24/7 unified daemon (`--with-api` adds FastAPI + Socket.IO single-process bus)
└── run_telegram.py    # IPv4-hardened Telegram bot bridge builder
```

---

## Quickstart: `systemd` (4GB RAM Ubuntu / Linux Server)

1. **Configure `.env` and Python virtualenv:**
   ```bash
   cp .env.example .env
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```
2. **Build & sync the PWA (`web/dist`) from Windows:**
   ```powershell
   .\deploy.ps1
   .\deploy\sync_web.ps1
   ```
3. **Run the verification suite:**
   ```bash
   .venv/bin/pytest -v
   ```
4. **Install `deploy/jarvis-core.service` (`--with-api` single-process mode):**
   Replace `YOUR_LINUX_USER` in `deploy/jarvis-core.service`, copy to `/etc/systemd/system/jarvis-core.service`, and enable:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now jarvis-core.service
   ```
   Optional 4GB RAM PostgreSQL tuning: `sudo -u postgres psql -f deploy/tune_postgres.sql`.

---

## Quickstart: Docker Compose (Multi-Stage Non-Root Build)

1. Create `.env` from `.env.example` with strong random values for `JWT_SECRET_KEY`, `TABLET_BRIDGE_TOKEN`, and `DATABASE_URL`.
2. Start PostgreSQL (`pgvector/pgvector:pg16`) + Jarvis (all host bindings stay strictly on `127.0.0.1`):
   ```bash
   docker compose -f deploy/docker-compose.yml up -d --build
   # Include optional local Ollama container:
   docker compose -f deploy/docker-compose.yml --profile ollama up -d --build
   ```
3. Put Cloudflare Tunnel (`deploy/cloudflared-config.example.yml`) or Nginx (`deploy/nginx.conf.example`) in front of `http://127.0.0.1:8000` for HTTPS + WebSockets.

---

## Further Documentation

- Android Tablet Notification Bridge: [`tablet-bridge/README.md`](tablet-bridge/README.md)
- Home Move & Live Cutover Checklist: [`deploy/HOME_MOVE_CHECKLIST.md`](deploy/HOME_MOVE_CHECKLIST.md)
