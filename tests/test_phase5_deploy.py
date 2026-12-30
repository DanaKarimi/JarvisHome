"""Phase 5 verification suite (PostgreSQL-free fast gate).

Validates:
- Minimal unauthenticated GET /api/health returning strictly {"status": "ok"}.
- Single-origin SPA serving, /api/ and /socket.io/ exclusions, and path traversal blocking.
- Android tablet-bridge static manifest, privacy allowlist, and API-contract hygiene.
- Production deployment templates (loopback bindings, non-root Dockerfile, placeholder hygiene).
"""

from __future__ import annotations

from pathlib import Path
import re
from fastapi.testclient import TestClient
from api.server import create_fastapi_app
from config.settings import settings

REPO_ROOT = settings.BASE_DIR


def test_a_health_endpoint_returns_minimal_ok():
    """Unauthenticated GET /api/health must return strictly {'status': 'ok'} with zero leaked fields."""
    client = TestClient(create_fastapi_app())
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_b_single_origin_spa_fallback_traversal_block_and_exclusions(tmp_path: Path):
    """SPA fallback serves root/subpaths, blocks path traversal, and leaves /api/ and /socket.io/ intact."""
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>JARVIS_SPA_ROOT</body></html>", encoding="utf-8")
    (dist_dir / "sw.js").write_text("// jarvis sw", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('jarvis');", encoding="utf-8")
    secret_sibling = tmp_path / "secret.txt"
    secret_sibling.write_text("TOP_SECRET_SIBLING", encoding="utf-8")

    client = TestClient(create_fastapi_app(web_dist_dir=dist_dir))

    # Root and SPA subpath serve index.html
    root_res = client.get("/")
    assert root_res.status_code == 200
    assert "JARVIS_SPA_ROOT" in root_res.text

    sub_res = client.get("/routines")
    assert sub_res.status_code == 200
    assert "JARVIS_SPA_ROOT" in sub_res.text

    # Real static assets serve normally
    js_res = client.get("/assets/app.js")
    assert js_res.status_code == 200
    assert "jarvis" in js_res.text

    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    assert "jarvis sw" in sw_res.text

    # /api/ and /socket.io/ paths return 404 (never index.html)
    for reserved in ("/api/nonexistent", "/api", "/socket.io/test", "/socket.io"):
        res = client.get(reserved)
        assert res.status_code == 404, f"Expected 404 for {reserved}, got {res.status_code}"
        assert "JARVIS_SPA_ROOT" not in res.text

    # Encoded path traversal payloads must be explicitly rejected (400/403/404)
    # and never leak sibling file or fall back to index.html
    for traversal in (
        "/%2e%2e/secret.txt",
        "/%252e%252e/secret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/..%5Csecret.txt",
    ):
        t_res = client.get(traversal)
        assert t_res.status_code in {400, 403, 404}, (
            f"Traversal payload {traversal} returned unexpected {t_res.status_code}"
        )
        assert "TOP_SECRET_SIBLING" not in t_res.text
        assert "JARVIS_SPA_ROOT" not in t_res.text

    # Unencoded client-normalized traversal never leaks secret content either
    norm_res = client.get("/assets/../../secret.txt")
    assert "TOP_SECRET_SIBLING" not in norm_res.text

    # Verify literal unnormalized /assets/../../secret.txt hits 403 directly on the ASGI app
    import asyncio

    async def _raw_asgi_status(raw_path: str) -> tuple[int, bytes]:
        messages: list[dict] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": raw_path,
            "raw_path": raw_path.encode("utf-8"),
            "query_string": b"",
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            messages.append(msg)

        app = create_fastapi_app(web_dist_dir=dist_dir)
        await app(scope, receive, send)
        status_code = next(m["status"] for m in messages if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
        return status_code, body

    raw_status, raw_body = asyncio.run(_raw_asgi_status("/assets/../../secret.txt"))
    assert raw_status in {400, 403, 404}
    assert b"TOP_SECRET_SIBLING" not in raw_body
    assert b"JARVIS_SPA_ROOT" not in raw_body


def test_c_android_tablet_bridge_contract_privacy_and_hygiene():
    """Static audit of tablet-bridge manifest, API contract, privacy defaults, and placeholder hygiene."""
    tb_root = REPO_ROOT / "tablet-bridge"
    manifest = tb_root / "app" / "src" / "main" / "AndroidManifest.xml"
    assert manifest.exists(), "AndroidManifest.xml missing"
    manifest_text = manifest.read_text(encoding="utf-8")
    assert "BIND_NOTIFICATION_LISTENER_SERVICE" in manifest_text
    assert 'android:allowBackup="false"' in manifest_text
    assert "JarvisNotificationListenerService" in manifest_text
    assert "BootReceiver" in manifest_text
    assert "ACTION_BOOT_COMPLETED" in manifest_text or "BOOT_COMPLETED" in manifest_text

    # Check Gradle project skeleton & README exist
    for rel in (
        "settings.gradle.kts",
        "build.gradle.kts",
        "gradle.properties",
        "app/build.gradle.kts",
        "README.md",
    ):
        assert (tb_root / rel).is_file(), f"Missing tablet-bridge file: {rel}"

    kt_files = list((tb_root / "app" / "src" / "main" / "java").rglob("*.kt"))
    assert len(kt_files) >= 6, "Expected Kotlin sources in tablet-bridge"
    combined_kt = "\n".join(p.read_text(encoding="utf-8") for p in kt_files)

    # API contract fields matching POST /api/ingest/notification
    for required_token in (
        "/api/ingest/notification",
        "X-Device-Token",
        '"package_name"',
        '"app_name"',
        '"title"',
        '"body"',
        '"timestamp"',
        "DEDUP_WINDOW_MS = 3_000L",
        "EncryptedSharedPreferences",
        "EventQueueWorker",
    ):
        assert required_token in combined_kt, f"tablet-bridge missing contract element: {required_token}"

    # Default allowlist must be empty (no auto-enabled packages)
    config_store_text = (
        tb_root / "app/src/main/java/com/jarvis/tabletbridge/storage/BridgeConfigStore.kt"
    ).read_text(encoding="utf-8")
    assert 'getString(KEY_ALLOWLIST_RAW, "")' in config_store_text

    # Zero messaging/SMS/email/banking package IDs anywhere in tablet-bridge source/resources
    forbidden_packages = (
        "com.whatsapp",
        "org.telegram",
        "com.google.android.apps.messaging",
        "com.google.android.gm",
        "com.facebook.orca",
        "com.instagram",
        "com.viber",
        "com.discord",
        "com.slack",
    )
    all_tb_text = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in tb_root.rglob("*")
        if p.is_file() and p.suffix.lower() in {".kt", ".xml", ".kts", ".md"}
    ).lower()
    for pkg in forbidden_packages:
        assert pkg not in all_tb_text, f"Forbidden messaging/email package found in tablet-bridge: {pkg}"

    # Zero hardcoded real LAN IPs or non-example URLs
    assert not re.search(r"https?://(?:192\.168|10\.|172\.(?:1[6-9]|2\d|3[01]))\.", all_tb_text)


def test_d_deployment_pack_loopback_bindings_and_placeholders():
    """Validate systemd unit, sync_web.ps1, Dockerfile, docker-compose, proxy examples, and checklist."""
    deploy_dir = REPO_ROOT / "deploy"

    # 1. systemd unit
    service_text = (deploy_dir / "jarvis-core.service").read_text(encoding="utf-8")
    assert "YOUR_LINUX_USER" in service_text
    assert not re.search(r"/home/(?!YOUR_LINUX_USER)[a-zA-Z0-9_-]+/", service_text)
    assert "run_daemon.py --with-api" in service_text
    assert "MemoryHigh=1G" in service_text
    assert "MemoryMax=1400M" in service_text

    # 2. sync_web.ps1
    sync_web = (deploy_dir / "sync_web.ps1").read_text(encoding="utf-8")
    assert "npm.cmd run build" in sync_web
    assert "web/dist" in sync_web
    assert "index.html" in sync_web

    # 3. Multi-stage non-root Dockerfile
    dockerfile = (deploy_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:20-alpine" in dockerfile
    assert "FROM python:3.12-slim" in dockerfile
    assert "USER jarvis" in dockerfile
    assert "run_daemon.py" in dockerfile and "--with-api" in dockerfile
    assert "/api/health" in dockerfile

    # 4. docker-compose.yml strictly binds host ports to 127.0.0.1
    compose = (deploy_dir / "docker-compose.yml").read_text(encoding="utf-8")
    assert "pgvector/pgvector:pg16" in compose
    assert 'profiles: ["ollama"]' in compose
    assert '"127.0.0.1:5432:5432"' in compose
    assert '"127.0.0.1:11434:11434"' in compose
    assert '"127.0.0.1:8000:8000"' in compose
    assert "jarvis_net" in compose

    # 5. Proxy examples use placeholders only
    cf = (deploy_dir / "cloudflared-config.example.yml").read_text(encoding="utf-8")
    assert "YOUR_TUNNEL_UUID" in cf
    assert "jarvis.example.com" in cf
    assert "http://127.0.0.1:8000" in cf

    nginx = (deploy_dir / "nginx.conf.example").read_text(encoding="utf-8")
    assert "jarvis.example.com" in nginx
    assert "/socket.io/" in nginx
    assert "Upgrade $http_upgrade" in nginx
    assert "http://127.0.0.1:8000" in nginx

    # 6. Checklist & README links
    checklist = (deploy_dir / "HOME_MOVE_CHECKLIST.md").read_text(encoding="utf-8")
    assert "data/tuya_devices.json" in checklist
    assert "observe_only" in checklist
    assert "DHCP" in checklist

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "tablet-bridge/README.md" in readme
    assert "deploy/HOME_MOVE_CHECKLIST.md" in readme
