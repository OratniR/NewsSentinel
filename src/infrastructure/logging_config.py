import logging
import os

from dotenv import load_dotenv

DEFAULT_LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
NOISY_LOGGERS = (
    "httpx",
    "httpcore",
    "aiosqlite",
    "apscheduler",
    "urllib3",
)


def resolve_log_level(level: str | None = None) -> int:
    raw = (level or os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    resolved = logging.getLevelName(raw)
    if isinstance(resolved, int):
        return resolved
    return logging.INFO


def configure_logging(level: str | None = None) -> int:
    """Configure application logging idempotently from LOG_LEVEL or explicit level."""
    numeric_level = resolve_log_level(level)
    root_logger = logging.getLogger()

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(DEFAULT_LOG_FORMAT))
        root_logger.addHandler(handler)

    root_logger.setLevel(numeric_level)
    for existing_handler in root_logger.handlers:
        existing_handler.setLevel(numeric_level)

    third_party_level = (
        logging.DEBUG if numeric_level <= logging.DEBUG else logging.WARNING
    )
    for logger_name in NOISY_LOGGERS:
        logging.getLogger(logger_name).setLevel(third_party_level)

    return numeric_level


def bootstrap_cli(level: str | None = None) -> int:
    """Load environment variables and configure logging for CLI entrypoints."""
    load_dotenv()
    return configure_logging(level)
