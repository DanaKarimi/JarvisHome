from pathlib import Path
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_PROJECT_DIR / ".env", override=True)


class Settings(BaseSettings):
    PROJECT_NAME: str = "Jarvis"
    BASE_DIR: Path = BASE_PROJECT_DIR

    # Database Configuration (set real credentials in .env, never commit secrets)
    DATABASE_URL: str = "postgresql://jarvis:CHANGE_ME@localhost:5432/jarvis_db"
    EMBEDDING_DIM: int = 384

    # Layer 1 Working Memory Cache Limits
    RAM_CACHE_MAX_USERS: int = 100
    RAM_CACHE_MAX_ITEMS_PER_USER: int = 200
    RAM_CACHE_TTL_SECONDS: int = 86400  # 24 hours

    # Logging Configuration
    LOG_DIR: Path = BASE_DIR / "logs"
    LOG_FILE: str = "jarvis.log"
    LOG_LEVEL: str = "INFO"
    LOG_ROTATION: str = "00:00"  # Daily rotation at midnight
    LOG_RETENTION: str = "30 days"
    LOG_COMPRESSION: str = "zip"
    LOG_MAX_TOTAL_BYTES: int = 500 * 1024 * 1024  # Strict 500MB total size cap

    # Workspace Sandbox Directory
    WORKSPACES_DIR: Path = BASE_DIR / "workspaces"

    # Phase 2: Multi-Tier LLM Brain Settings (Online vs Local Ollama)
    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str = "https://openrouter.ai/api/v1"
    FAST_MODEL: str = "google/gemini-2.5-flash"
    DEEP_MODEL: str = "google/gemini-2.5-pro"
    LOCAL_LLM_BASE_URL: str = "http://127.0.0.1:11434/v1"
    LOCAL_LLM_API_KEY: str = "ollama"
    LOCAL_MODEL: str = "qwen2.5:1.5b"
    OFFLINE_MODE: bool = False
    LLM_TIMEOUT_SECONDS: int = 20

    # Phase 5: Multimodal & Channel Adapter Settings
    TELEGRAM_BOT_TOKEN: str | None = None
    TELEGRAM_ALLOWED_MAP: str = "{}"  # JSON mapping of telegram_chat_id -> username
    ENABLE_LOCAL_STT_FALLBACK: bool = True

    # External Tools, Web API & IoT Settings (configured via .env)
    CRYPTO_SCANNER_DIR: Path = BASE_PROJECT_DIR.parent / "crypto-scanner"
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8000
    JWT_SECRET_KEY: str = "CHANGE_ME_STRONG_RANDOM_SECRET"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 10080
    TABLET_BRIDGE_TOKEN: str = "CHANGE_ME_DEVICE_TOKEN"
    TABLET_INGEST_RATE_LIMIT_PER_MINUTE: int = 60
    TUYA_LOCAL_CONFIG_PATH: Path = BASE_PROJECT_DIR / "data" / "tuya_devices.json"
    PATTERN_MIN_EVIDENCE: int = 3
    PATTERN_MIN_CONFIDENCE: float = 0.7
    PATTERN_DISCOVERY_INTERVAL_MINUTES: int = 30

    model_config = SettingsConfigDict(
        env_file=str(BASE_PROJECT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
