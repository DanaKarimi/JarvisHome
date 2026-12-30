"""Automated Security Hygiene Gate for the Jarvis repository."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
from config.settings import settings


REPO_ROOT = settings.BASE_DIR

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "logs",
    "data",
    "uploads",
    "workspaces",
    "node_modules",
    "dist",
    "build",
    ".gradle",
}

EXCLUDED_EXTENSIONS = {
    ".pyc",
    ".pyo",
    ".zip",
    ".gz",
    ".tar",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".ogg",
    ".mp3",
    ".wav",
    ".pdf",
    ".db",
    ".sqlite",
    ".sqlite3",
}

# Build sensitive regex patterns without embedding literal secret markers in source
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/OpenRouter API key", re.compile(r"\b(?:sk|or)-[A-Za-z0-9_-]{20,}\b")),
    ("NVIDIA API key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("GitHub PAT", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    (
        "Private key block",
        re.compile(r"-----BEGIN " + r"(?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ),
    (
        "Hardcoded PostgreSQL password",
        re.compile("postgresql" + r"://[^:\s/]+:(?!CHANGE_ME|YOUR_PASSWORD|<password>)[^@\s]+@"),
    ),
    (
        "Hardcoded Bearer token",
        re.compile(r"Bearer\s+(?!\{)[A-Za-z0-9._-]{24,}"),
    ),
]


def _iter_repo_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts):
            continue
        # Skip real local .env files (runtime-only, git-ignored), while keeping .env.example scanned
        if path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example"):
            continue
        if path.suffix.lower() in EXCLUDED_EXTENSIONS:
            continue
        files.append(path)
    return sorted(files)


def test_gitignore_excludes_sensitive_paths():
    """Verify .gitignore strictly excludes secrets, local DBs, runtime data, and build artifacts."""
    gitignore = REPO_ROOT / ".gitignore"
    assert gitignore.exists(), ".gitignore must exist at repository root"

    lines = {line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines() if line.strip()}
    required_entries = {
        ".env",
        ".env.*",
        "!.env.example",
        "*.key",
        "*.pem",
        "*.db",
        "*.sqlite*",
        "data/",
        "logs/",
        "uploads/",
        ".venv/",
        "__pycache__/",
        ".pytest_cache/",
        "web/node_modules/",
        "web/dist/",
        "*.tsbuildinfo",
        "web/tsconfig.tsbuildinfo",
        "tablet-bridge/.gradle/",
        "tablet-bridge/build/",
        "tablet-bridge/app/build/",
        "tablet-bridge/local.properties",
        "*.apk",
        "*.jks",
        "*.keystore",
    }
    missing = sorted(required_entries - lines)
    assert not missing, f".gitignore is missing required security/hygiene entries: {missing}"


def test_no_hardcoded_secrets_in_repository():
    """Scan all non-ignored source and config files for accidental API keys, tokens, or private keys."""
    findings: list[str] = []
    for fpath in _iter_repo_files(REPO_ROOT):
        try:
            content = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = fpath.relative_to(REPO_ROOT).as_posix()
        for label, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(content):
                line_no = content.count("\n", 0, match.start()) + 1
                findings.append(f"{rel}:{line_no} matched [{label}]")

    assert not findings, "Hardcoded secret(s) detected in repository:\n" + "\n".join(findings)


def test_env_example_exists_and_has_no_real_credentials():
    """Confirm .env.example exists, documents core variables, and contains zero real credentials."""
    env_example = REPO_ROOT / ".env.example"
    assert env_example.exists(), ".env.example must exist at repository root"

    text = env_example.read_text(encoding="utf-8")
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        parsed[key.strip()] = val.strip()

    for expected_key in (
        "DATABASE_URL",
        "LLM_API_KEY",
        "LOCAL_LLM_BASE_URL",
        "LOCAL_MODEL",
        "TELEGRAM_BOT_TOKEN",
        "API_HOST",
        "API_PORT",
        "JWT_SECRET_KEY",
        "JWT_EXPIRE_MINUTES",
        "TABLET_BRIDGE_TOKEN",
        "TUYA_LOCAL_CONFIG_PATH",
        "PATTERN_MIN_EVIDENCE",
        "PATTERN_MIN_CONFIDENCE",
    ):
        assert expected_key in parsed, f".env.example missing documented key: {expected_key}"

    assert parsed["LLM_API_KEY"] == "", ".env.example LLM_API_KEY must remain empty"
    assert parsed["TELEGRAM_BOT_TOKEN"] == "", ".env.example TELEGRAM_BOT_TOKEN must remain empty"
    assert parsed["JWT_SECRET_KEY"] == "" or parsed["JWT_SECRET_KEY"].startswith("CHANGE_ME"), (
        ".env.example JWT_SECRET_KEY must remain empty or use a CHANGE_ME placeholder"
    )
    assert parsed["TABLET_BRIDGE_TOKEN"] == "" or parsed["TABLET_BRIDGE_TOKEN"].startswith("CHANGE_ME"), (
        ".env.example TABLET_BRIDGE_TOKEN must remain empty or use a CHANGE_ME placeholder"
    )
    assert "CHANGE_ME" in parsed["DATABASE_URL"], ".env.example DATABASE_URL must use a placeholder password"


def test_deploy_script_and_modular_scaffolding():
    """Verify deploy.ps1 excludes secrets/builds/runtime data and modular scaffolding directories exist."""
    deploy_ps1 = REPO_ROOT / "deploy.ps1"
    assert deploy_ps1.exists(), "deploy.ps1 must exist"
    deploy_text = deploy_ps1.read_text(encoding="utf-8")
    for required_exclude in ("node_modules", "dist", "uploads", "data", "logs", ".env", ".git"):
        assert f'--exclude="{required_exclude}"' in deploy_text, (
            f"deploy.ps1 must exclude '{required_exclude}'"
        )

    for scaffold_dir in ("api", "iot", "web", "tablet-bridge"):
        assert (REPO_ROOT / scaffold_dir).is_dir(), f"Missing modular scaffolding directory: {scaffold_dir}/"


def test_git_never_tracks_uploads_or_web_build_artifacts():
    """Confirm runtime uploads, web builds, and Android build/keystore artifacts contain zero Git-tracked files."""
    if not (REPO_ROOT / ".git").exists():
        return
    result = subprocess.run(
        [
            "git",
            "ls-files",
            "uploads/",
            "web/node_modules/",
            "web/dist/",
            "tablet-bridge/.gradle/",
            "tablet-bridge/build/",
            "tablet-bridge/app/build/",
            "tablet-bridge/local.properties",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    tracked = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    assert not tracked, f"Forbidden runtime/build artifacts tracked by Git: {tracked}"
