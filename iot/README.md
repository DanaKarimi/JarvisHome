# Jarvis IoT & Pattern Discovery (`iot/`)

Local-first smart home control and autonomous behavioral automation layer.

## Planned Responsibilities
- **QuixHome / Tuya LAN Driver:** Direct local-network control (zero cloud round-trips) with device keys loaded exclusively from `data/tuya_devices.json` (git-ignored)
- **Wi-Fi TV & Presence State Monitor:** Lightweight passive LAN state tracking for media/living-room context
- **Autonomous Pattern Discovery Engine:** Detects recurring household routines and proposes opt-in automations governed by `core.guardrails`
