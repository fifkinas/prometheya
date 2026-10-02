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


class _LineBreakFilter(logging.Filter):
    r"""One record, one line («M2-20d», 03.10.2026).

    Messages carry text people typed — a printer's label, an agent's hostname,
    a name — and a newline inside one would start a line of its own that reads
    like a record the server never wrote («[ERROR] … пароль скинуто»). The
    rendered message has its `\r` and `\n` written out as the two characters
    instead. A traceback is untouched: the formatter renders it from
    `exc_info` after the message, and its line breaks are the server's own.
    Attached to the handlers for the same reason as the tag filter above.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "\n" in message or "\r" in message:
            record.msg = message.replace("\r", "\\r").replace("\n", "\\n")
            record.args = None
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
file_handler.addFilter(_LineBreakFilter())

# 2. Console handler (so docker logs works too)
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(formatter)
console_handler.addFilter(_ContextTagFilter())
console_handler.addFilter(_LineBreakFilter())

# Attach the handlers to the logger
logger.addHandler(file_handler)
logger.addHandler(console_handler)
