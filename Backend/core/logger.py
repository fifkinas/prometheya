import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core.log_context import log_context

# The log directory inside Backend; in the container it is the logs volume.
LOGS_DIR = Path("logs")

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


def file_handler_for(logs_dir: Path) -> RotatingFileHandler | None:
    """The app.log handler (at most 5 files of 5 MB each), or None.

    None when the file cannot be opened, and the reason goes to stderr. This
    runs at import, so an exception here was the whole backend refusing to
    start -- and since «M2-20i» (03.10.2026) the process is uid 1000, while the
    plant's logs folder was created by root. A log file is worth a line in
    `docker logs`, never a dead plant: the console handler below still carries
    every record.
    """
    try:
        logs_dir.mkdir(exist_ok=True)
        return RotatingFileHandler(
            logs_dir / "app.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
    except OSError as exc:
        # Not through a logger: this is the logger, and it is not built yet.
        sys.stderr.write(
            f"Log file {logs_dir / 'app.log'} is not writable ({exc}); "
            "logging to stdout only. Give the folder to uid 1000.\n"
        )
        return None


# 1. File handler
file_handler = file_handler_for(LOGS_DIR)

# 2. Console handler (so docker logs works too)
console_handler = logging.StreamHandler(sys.stdout)

for handler in (file_handler, console_handler):
    if handler is None:
        continue
    handler.setFormatter(formatter)
    handler.addFilter(_ContextTagFilter())
    handler.addFilter(_LineBreakFilter())
    logger.addHandler(handler)
