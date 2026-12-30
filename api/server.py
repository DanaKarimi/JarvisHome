"""FastAPI + async Socket.IO ASGI entrypoint for the Jarvis Web, IoT, & Tablet Bridge."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import socketio
from api.auth import authenticate_jwt_user
from api.routes_auth import router as auth_router
from api.routes_core import router as core_router
from api.routes_family import router as family_router
from api.routes_floorplan import router as floorplan_router
from api.routes_ingest import SlidingWindowRateLimiter, router as ingest_router
from api.routes_iot import router as iot_router
from config.settings import settings
from core.logger import jarvis_logger
from core.orchestrator import JarvisOrchestrator
from family.handshake import AgentHandshakeManager
from iot.anomaly_detector import HouseholdAnomalyDetector
from iot.manager import SmartHomeManager
from iot.pattern_discovery import PatternDiscoveryEngine
from multimodal.floorplan_extractor import FloorplanVisionExtractor


def _extract_socket_token(environ: dict[str, Any], auth: dict[str, Any] | None) -> str | None:
    if isinstance(auth, dict) and auth.get("token"):
        raw = str(auth["token"]).strip()
        return raw.removeprefix("Bearer ").strip()

    auth_header = environ.get("HTTP_AUTHORIZATION")
    if isinstance(auth_header, str) and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()

    query_str = environ.get("QUERY_STRING", "")
    if isinstance(query_str, str) and "token=" in query_str:
        for part in query_str.split("&"):
            if part.startswith("token="):
                return part.split("=", 1)[1].strip()
    return None


def create_fastapi_app(
    orchestrator: JarvisOrchestrator | None = None,
    sio: socketio.AsyncServer | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    smart_home: SmartHomeManager | None = None,
    pattern_engine: PatternDiscoveryEngine | None = None,
    anomaly_detector: HouseholdAnomalyDetector | None = None,
    floorplan_extractor: FloorplanVisionExtractor | None = None,
    handshake_manager: AgentHandshakeManager | None = None,
    web_dist_dir: Path | None = None,
) -> FastAPI:
    """Create the configured FastAPI application with attached Socket.IO server, IoT manager, and DB state."""
    orch = orchestrator or JarvisOrchestrator()
    sio_server = sio or socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
    limiter = rate_limiter or SlidingWindowRateLimiter(
        max_requests=settings.TABLET_INGEST_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
    )
    sh_manager = smart_home or SmartHomeManager(db_manager=orch.memory.db, sio=sio_server)
    pat_engine = pattern_engine or PatternDiscoveryEngine(
        db_manager=orch.memory.db,
        brain_router=orch.brain,
        trace_manager=orch.traces,
    )
    anom_detector = anomaly_detector or HouseholdAnomalyDetector(
        db_manager=orch.memory.db,
        sio=sio_server,
        trace_manager=orch.traces,
    )
    fp_extractor = floorplan_extractor or FloorplanVisionExtractor(
        multimodal_processor=orch.multimodal,
        brain_router=orch.brain,
    )
    hs_manager = handshake_manager or AgentHandshakeManager(
        db_manager=orch.memory.db,
        governor=orch.governor,
        trace_manager=orch.traces,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        orch.memory.initialize()
        (settings.BASE_DIR / "uploads" / "floorplans").mkdir(parents=True, exist_ok=True)
        jarvis_logger.info("Jarvis Web API lifespan initialized PostgreSQL schema")
        yield

    api = FastAPI(
        title=f"{settings.PROJECT_NAME} Web & Household Core API",
        version="4.0.0",
        lifespan=lifespan,
    )
    api.state.orchestrator = orch
    api.state.db = orch.memory.db
    api.state.sio = sio_server
    api.state.ingest_rate_limiter = limiter
    api.state.smart_home = sh_manager
    api.state.pattern_engine = pat_engine
    api.state.anomaly_detector = anom_detector
    api.state.floorplan_extractor = fp_extractor
    api.state.handshake_manager = hs_manager

    @sio_server.event
    async def connect(sid: str, environ: dict[str, Any], auth: dict[str, Any] | None = None) -> bool:
        token = _extract_socket_token(environ, auth)
        if not token:
            jarvis_logger.bind(sid=sid).warning("Rejected Socket.IO connection without JWT token")
            return False
        try:
            user = authenticate_jwt_user(token, orch.memory.db)
        except HTTPException as exc:
            jarvis_logger.bind(sid=sid, detail=exc.detail).warning("Rejected unauthorized Socket.IO connection")
            return False

        uid = int(user["id"])
        role = str(user.get("role") or "member").strip().lower()
        await sio_server.save_session(sid, {"user_id": uid, "role": role})
        await sio_server.enter_room(sid, f"user:{uid}")
        await sio_server.enter_room(sid, "household")
        if role == "admin":
            await sio_server.enter_room(sid, "admins")
        jarvis_logger.bind(sid=sid, user_id=uid, role=role).info("Authenticated Socket.IO client connected")
        return True

    @sio_server.event
    async def disconnect(sid: str) -> None:
        jarvis_logger.bind(sid=sid).debug("Socket.IO client disconnected")

    @api.get("/api/health", tags=["health"])
    def healthcheck() -> dict[str, str]:
        return {"status": "ok"}

    api.include_router(auth_router)
    api.include_router(core_router)
    api.include_router(family_router)
    api.include_router(ingest_router)
    api.include_router(iot_router)
    api.include_router(floorplan_router)

    web_dist = Path(web_dist_dir) if web_dist_dir is not None else (settings.BASE_DIR / "web" / "dist")
    if web_dist.is_dir():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            api.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web_assets")

        web_dist_resolved = web_dist.resolve()

        @api.get("/{full_path:path}", include_in_schema=False)
        def serve_pwa_spa(full_path: str):
            decoded = unquote(unquote(full_path))
            normalized = decoded.lstrip("/")
            if (
                normalized == "api"
                or normalized.startswith("api/")
                or normalized == "socket.io"
                or normalized.startswith("socket.io/")
            ):
                raise HTTPException(status_code=404, detail="Not found")

            if "\\" in decoded or "\x00" in decoded:
                raise HTTPException(status_code=403, detail="Forbidden path")

            parts = [p for p in decoded.split("/") if p]
            if any(p == ".." for p in parts):
                raise HTTPException(status_code=403, detail="Forbidden path")

            if full_path:
                candidate = (web_dist_resolved / normalized).resolve()
                if not candidate.is_relative_to(web_dist_resolved):
                    raise HTTPException(status_code=403, detail="Forbidden path")
                if candidate.is_file():
                    return FileResponse(str(candidate))

            index_file = web_dist_resolved / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
            raise HTTPException(status_code=404, detail="Frontend build not found")

    return api


def create_asgi_app(
    orchestrator: JarvisOrchestrator | None = None,
    sio: socketio.AsyncServer | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    smart_home: SmartHomeManager | None = None,
    pattern_engine: PatternDiscoveryEngine | None = None,
    anomaly_detector: HouseholdAnomalyDetector | None = None,
    floorplan_extractor: FloorplanVisionExtractor | None = None,
    handshake_manager: AgentHandshakeManager | None = None,
    web_dist_dir: Path | None = None,
) -> socketio.ASGIApp:
    """Wrap FastAPI with Socket.IO ASGIApp for Uvicorn / Hypercorn."""
    api = create_fastapi_app(
        orchestrator=orchestrator,
        sio=sio,
        rate_limiter=rate_limiter,
        smart_home=smart_home,
        pattern_engine=pattern_engine,
        anomaly_detector=anomaly_detector,
        floorplan_extractor=floorplan_extractor,
        handshake_manager=handshake_manager,
        web_dist_dir=web_dist_dir,
    )
    return socketio.ASGIApp(api.state.sio, other_asgi_app=api)


fastapi_app = create_fastapi_app()
app = socketio.ASGIApp(fastapi_app.state.sio, other_asgi_app=fastapi_app)
