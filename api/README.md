# Jarvis Web API (`api/`)

Modular FastAPI + Socket.IO web, authentication, and real-time event layer for the Jarvis Autonomous Agent OS.

## Planned Responsibilities
- Per-user JWT authentication and strict `user_id` request scoping
- REST endpoints delegating to `core.orchestrator.JarvisOrchestrator`, `family.shared_board.SharedFamilyBoard`, and `core.guardrails.GuardrailManager`
- Real-time Socket.IO broadcasts for 2D floorplan IoT state updates, proactive notifications, and RED-light approval prompts
