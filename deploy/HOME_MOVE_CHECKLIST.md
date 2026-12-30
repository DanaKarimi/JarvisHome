# Jarvis Home Move & Live Cutover Checklist

Use this concise checklist when moving Jarvis onto a new home network or performing a live production cutover.

## 1. Secrets & Server Environment (`.env`)
- [ ] Copy `.env.example` to `.env` on the server (never commit `.env`).
- [ ] Generate strong random secrets (e.g., `openssl rand -hex 32`) for:
  - `JWT_SECRET_KEY`
  - `TABLET_BRIDGE_TOKEN`
- [ ] Set a strong PostgreSQL password in `DATABASE_URL`.
- [ ] Verify `API_HOST=127.0.0.1` (unless running behind Docker internal networking) and `API_PORT=8000`.
- [ ] Keep `LLM_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_ALLOWED_MAP` populated only in `.env`.

## 2. Router DHCP Reservations
Assign static DHCP leases in your router so local drivers never lose devices after reboots:
- [ ] Ubuntu host server
- [ ] Wall-mounted Android tablet
- [ ] Smart TV (Wi-Fi TV probe target)
- [ ] QuixHome / Tuya Wi-Fi switches, lights, and plugs

## 3. QuixHome / Tuya Local LAN Keys (`data/tuya_devices.json`)
- [ ] Create `data/tuya_devices.json` on the server (git-ignored and excluded by `deploy.ps1`).
- [ ] Populate each device's `id`, reserved LAN `ip`, `local_key`, and protocol `version` (e.g. `3.3` or `3.4`).
- [ ] Never place real `local_key` values in Git-tracked files or test fixtures.

## 4. Non-Smart-Sensor Fixture Guardrails (`observe_only`)
- [ ] In the **Admin Panel** (or **2D Studio Editor**), register each smart home device.
- [ ] Mark any fixture driven by non-smart/dumb motion sensors (e.g., bathroom motion lights) as **`observe_only`** so Jarvis monitors state on the dashboard without auto-toggling it.

## 5. Interactive Floorplan Bootstrap
- [ ] Open the PWA and register the first account (auto-bootstrapped as `admin`).
- [ ] Open **Home Radar -> 2D Editor**, click **Photo/Sketch to 2D**, upload a quick photo or sketch of your floorplan (saved strictly in git-ignored `uploads/floorplans/`), adjust room labels/sizes, pin your IoT devices, and click **Save**.

## 6. Wall Tablet Bridge APK Setup
- [ ] Build and install `tablet-bridge/` APK (see [`../tablet-bridge/README.md`](../tablet-bridge/README.md)).
- [ ] Configure Server Base URL, `TABLET_BRIDGE_TOKEN`, and **opt-in smart-home package allowlist** (leave messaging, SMS, email, and banking apps excluded).
- [ ] Enable **Notification Access** and set Battery Optimization to **Unrestricted / Don't Optimize**.
- [ ] Tap **Send Test Lock Event** and verify it appears live in Home Radar's feed.
- [ ] Create a dedicated `kiosk`-role user for the wall tablet so it boots directly into **Ambient Kiosk Mode** with zero access to personal chats or private tasks.

## 7. Single-Origin Cutover & Health Verification
- [ ] Sync backend code (`.\deploy.ps1`) and build/sync PWA assets (`.\deploy\sync_web.ps1`).
- [ ] Replace `YOUR_LINUX_USER` in `deploy/jarvis-core.service`, install to `/etc/systemd/system/jarvis-core.service`, and enable `--with-api` single-process mode (note `MemoryHigh=1G` / `MemoryMax=1400M` headroom on 4GB RAM servers):
  ```bash
  sudo systemctl daemon-reload
  sudo systemctl enable --now jarvis-core.service
  ```
- [ ] Optionally apply PostgreSQL tuning: `sudo -u postgres psql -f deploy/tune_postgres.sql`.
- [ ] Confirm `curl -s http://127.0.0.1:8000/api/health` returns `{"status":"ok"}`.
- [ ] Configure Cloudflare Tunnel (`deploy/cloudflared-config.example.yml`) or Nginx (`deploy/nginx.conf.example`) for HTTPS + WebSockets.

## 8. Future Presence Sensor Extension (`presence_hook`)
- [ ] Room occupancy/BLE/mmWave sensors can report directly via `iot/drivers/presence_hook.py` as `category="presence_sensor"` devices — automatically feeding the 2D Radar and the local Ollama Pattern Discovery Engine with zero hardcoded rules.
