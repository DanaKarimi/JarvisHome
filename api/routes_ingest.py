"""Tablet notification ingestion endpoint with device-token auth, rate limiting, and Socket.IO broadcast."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import hashlib
import hmac
import threading
import time
from typing import Any
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from api.auth import get_db
from api.routes_core import serialize_record
from config.settings import settings
from core.logger import jarvis_logger
from memory.database import DatabaseManager

router = APIRouter(tags=["ingest"])


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by hashed token."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, raw_key: str) -> bool:
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key_hash, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


class TabletNotificationPayload(BaseModel):
    package_name: str = Field(..., min_length=1, max_length=200)
    app_name: str = Field(..., min_length=1, max_length=120)
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=4000)
    timestamp: datetime | str | None = None
    extras: dict[str, Any] = Field(default_factory=dict)


def classify_household_notification(
    package_name: str,
    app_name: str,
    title: str,
    body: str,
) -> str:
    """Classify raw Android notification metadata into a structured household event_type."""
    combined = f"{package_name} {app_name} {title} {body}".lower()
    if any(kw in combined for kw in ("lock", "door", "quixlock", "ttlock", "قفل", "درب")):
        return "smart_lock"
    if any(kw in combined for kw in ("camera", "motion", "alarm", "sensor", "intrusion", "دزدگیر", "دوربین")):
        return "security_sensor"
    if any(kw in combined for kw in ("bravia", "tizen", "webos", "smart tv", "television", "تلویزیون")):
        return "tv_state"
    if any(kw in combined for kw in ("quix", "tuya", "smartlife", "smart life", "switch", "plug", "light")):
        return "quixhome_alert"
    return "notification"


def _verify_device_token(
    request: Request,
    x_device_token: str | None = Header(default=None, alias="X-Device-Token"),
) -> str:
    expected = (settings.TABLET_BRIDGE_TOKEN or "").strip()
    if not expected or expected.startswith("CHANGE_ME"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tablet bridge device token is not configured",
        )
    if not x_device_token or not hmac.compare_digest(x_device_token.strip(), expected):
        jarvis_logger.warning("Rejected tablet ingest request with missing or invalid X-Device-Token")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Device-Token",
        )

    limiter: SlidingWindowRateLimiter | None = getattr(request.app.state, "ingest_rate_limiter", None)
    if limiter is not None and not limiter.allow(x_device_token.strip()):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Device ingest rate limit exceeded",
        )
    return x_device_token.strip()


@router.post("/api/ingest/notification", status_code=status.HTTP_201_CREATED)
async def ingest_tablet_notification(
    payload: TabletNotificationPayload,
    request: Request,
    _device_token: str = Depends(_verify_device_token),
    db: DatabaseManager = Depends(get_db),
) -> dict[str, Any]:
    """
    Ingest a background Android notification from the tablet bridge, classify and persist
    it into `household_events`, and broadcast `household_event` over Socket.IO.
    """
    event_type = classify_household_notification(
        package_name=payload.package_name,
        app_name=payload.app_name,
        title=payload.title,
        body=payload.body,
    )
    device_ts = (
        payload.timestamp.isoformat()
        if isinstance(payload.timestamp, datetime)
        else payload.timestamp
    )
    metadata = {
        "device_timestamp": device_ts,
        "extras": payload.extras,
    }
    created = db.create_household_event(
        source_app=payload.app_name,
        package_name=payload.package_name,
        title=payload.title,
        body=payload.body,
        event_type=event_type,
        metadata_json=metadata,
    )
    serialized = serialize_record(created)

    sio = getattr(request.app.state, "sio", None)
    if sio is not None:
        await sio.emit("household_event", serialized)

    anomaly: dict[str, Any] | None = None
    detector = getattr(request.app.state, "anomaly_detector", None)
    if detector is not None:
        anomaly = await detector.evaluate_event(created)

    return {"status": "ingested", "event": serialized, "anomaly": anomaly}
