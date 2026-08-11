"""
One correlation tag on every log line (audit F-2).

Request lines interleave with the scheduler's and the kiosk socket's in a
single stream; "which lines belong to that failed 17:40 export" used to be
answered by reading timestamps. A ContextVar carries a short tag — request
id, job name, or socket id — and the logger's handlers stamp it on every
record, so one grep on the tag reconstructs one flow from the shared log.

A ContextVar, not a global: the tag follows the asyncio task that set it,
so concurrent requests never overwrite each other's ids.
"""

from contextvars import ContextVar

# What the log shows when nothing set a tag (startup lines, the bot process).
NO_CONTEXT = "-"

log_context: ContextVar[str] = ContextVar("log_context", default=NO_CONTEXT)
