import sys
from pathlib import Path
from loguru import logger
from config.settings import settings


def enforce_log_size_cap(log_dir: Path, max_bytes: int) -> None:
    """Strictly enforces a total size cap on the log directory by deleting oldest archive files first."""
    if not log_dir.exists():
        return

    files = [f for f in log_dir.iterdir() if f.is_file()]
    total_size = sum(f.stat().st_size for f in files)
    if total_size <= max_bytes:
        return

    # Sort files by modification time ascending (oldest first), keeping active jarvis.log last
    active_log_name = settings.LOG_FILE
    archival_files = sorted(
        [f for f in files if f.name != active_log_name],
        key=lambda f: f.stat().st_mtime,
    )

    for f in archival_files:
        if total_size <= max_bytes:
            break
        try:
            f_size = f.stat().st_size
            f.unlink()
            total_size -= f_size
        except OSError:
            pass

    # If active log itself exceeds max_bytes, truncate it
    active_log = log_dir / active_log_name
    if total_size > max_bytes and active_log.exists():
        try:
            with active_log.open("r+b") as fp:
                fp.truncate(max_bytes // 2)
        except OSError:
            pass


def setup_logger():
    """Configures loguru with daily rotation, .zip compression, 30-day retention, and strict 500MB cap."""
    settings.LOG_DIR.mkdir(parents=True, exist_ok=True)
    enforce_log_size_cap(settings.LOG_DIR, settings.LOG_MAX_TOTAL_BYTES)

    log_path = settings.LOG_DIR / settings.LOG_FILE

    logger.remove()
    logger.add(
        sys.stderr,
        level=settings.LOG_LEVEL,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
    )

    logger.add(
        str(log_path),
        level=settings.LOG_LEVEL,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {extra} - {message}",
        rotation=settings.LOG_ROTATION,
        retention=settings.LOG_RETENTION,
        compression=settings.LOG_COMPRESSION,
        enqueue=False,
    )
    return logger


jarvis_logger = setup_logger()
