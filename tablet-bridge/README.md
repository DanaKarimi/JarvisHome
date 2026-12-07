# Jarvis Android Tablet Bridge (`tablet-bridge/`)

Lightweight Android background `NotificationListenerService` companion bridge.

## Planned Responsibilities
- Captures opt-in household/system notifications on a wall-mounted Android tablet and forwards filtered payloads over LAN to Jarvis's `api/` ingestion endpoint
- Runs strictly on local Wi-Fi with token-based authentication configured at runtime (never hardcoded in source)
