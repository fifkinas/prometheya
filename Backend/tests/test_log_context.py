"""
Every log line carries the tag of the flow that wrote it (F-2).

The backend's requests, scheduler jobs and kiosk sockets all log into one
stream; without a correlation tag, "which lines belong to that failed
17:40 export" was answered by reading timestamps. These tests pin the
three tagging points: the HTTP middleware (request id, echoed back in
X-Request-ID), job_guard (job name), and the handler filter's default.
"""

import logging

import pytest

from core.log_context import NO_CONTEXT, log_context
from core.logger import _ContextTagFilter, logger
from services.scheduler_service import job_guard

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Capture(logging.Handler):
    """
    A handler wearing the real filter, so the tag is read at emit time —
    inside the flow's context — exactly as the file and console handlers do.
    """

    def __init__(self):
        super().__init__()
        self.records: list[logging.LogRecord] = []
        self.addFilter(_ContextTagFilter())

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def capture():
    handler = _Capture()
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)


async def test_every_request_gets_its_own_id_back(client):
    first = await client.get("/")
    second = await client.get("/")

    rid = first.headers.get("x-request-id")
    assert rid and len(rid) == 8, "the request id must come back to the client"
    assert second.headers["x-request-id"] != rid, "ids are per-request, not per-process"
    assert log_context.get() == NO_CONTEXT, "the tag must not leak past the request"


async def test_job_guard_tags_lines_with_the_job_name(capture):
    @job_guard("Тестова задача")
    async def noisy_job():
        logger.info("a line from inside the job")

    await noisy_job()

    records = [r for r in capture.records if r.getMessage() == "a line from inside the job"]
    assert records, "the job's line must reach the log"
    assert records[0].ctx == "job:Тестова задача"
    assert log_context.get() == NO_CONTEXT, "the tag must not leak past the job"


async def test_lines_outside_any_flow_show_a_dash(capture):
    logger.info("a startup-style line")

    assert capture.records[-1].ctx == NO_CONTEXT


async def test_child_loggers_reach_the_shared_handlers(capture):
    # auth_service / db_crud / auth_router / passwords used to log under bare
    # root-level names: with no handler on root, their INFO lines vanished.
    # As "prometheya.*" children they propagate into the shared handlers,
    # whose filter tags them — a child's line arrives like anyone else's.
    token = log_context.set("req:deadbeef")
    try:
        logging.getLogger("prometheya.auth_service").info("a child logger's line")
    finally:
        log_context.reset(token)

    records = [r for r in capture.records if r.getMessage() == "a child logger's line"]
    assert records, "a child logger's line must reach the shared handlers"
    assert records[0].ctx == "req:deadbeef"
