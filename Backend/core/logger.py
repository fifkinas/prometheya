import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core.log_context import log_context

# Create the log directory inside Backend if it does not exist
LOGS_DIR = Path("logs")
LOGS_DIR.mkdir(exist_ok=True)

# Configure the logger
logger = logging.getLogger("prometheya")
logger.setLevel(logging.INFO)


class _ContextTagFilter(logging.Filter):
    """
    Stamps the current flow's tag (request id / job name / socket id) on
    every record. Attached to the handlers, not the logger: records from
    child loggers ("prometheya.auth_service" and friends) reach the
    handlers by propagation without ever passing the parent logger's own
    filters.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.ctx = log_context.get()
        return True


# Format: [2026-05-04 14:30:00] [INFO] [req:1a2b3c4d] - Message
formatter = logging.Formatter(
    "%(asctime)s [%(levelname)s] [%(ctx)s] - %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
)

# 1. File handler (at most 5 files of 5 MB each)
file_handler = RotatingFileHandler(
    LOGS_DIR / "app.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
file_handler.setFormatter(formatter)
file_handler.addFilter(_ContextTagFilter())

# 2. Console handler (so docker logs works too)
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(formatter)
console_handler.addFilter(_ContextTagFilter())

# Attach the handlers to the logger
logger.addHandler(file_handler)
logger.addHandler(console_handler)
