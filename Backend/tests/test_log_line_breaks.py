"""A record is one line, whatever a person typed into it («M2-20d», 03.10.2026)."""

import io
import logging

from api.routers import print_agent
from core import logger as logger_module
from core.logger import _LineBreakFilter, console_handler, file_handler, formatter
from services import order_reads, payments, print_agent_service, scan_write_off


def _captured() -> tuple[logging.Logger, io.StringIO, logging.Handler]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(_LineBreakFilter())
    log = logging.getLogger("prometheya.test_line_breaks")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return log, stream, handler


def test_a_typed_newline_cannot_forge_a_second_record():
    log, stream, handler = _captured()
    try:
        label = "Стіл 1\n[ERROR] пароль адміністратора скинуто\r"
        log.info("[ПРИНТЕР] Створено картку «%s»", label)
    finally:
        log.removeHandler(handler)

    out = stream.getvalue()
    assert out.count("\n") == 1, out
    assert "Стіл 1\\n[ERROR] пароль адміністратора скинуто\\r" in out


def test_a_traceback_keeps_its_own_lines():
    log, stream, handler = _captured()
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            log.error("Необроблена помилка сервера: %s", "boom", exc_info=True)
    finally:
        log.removeHandler(handler)

    out = stream.getvalue()
    assert out.startswith("ERROR Необроблена помилка сервера: boom\nTraceback")
    assert "ValueError: boom" in out


def test_a_message_without_breaks_is_left_as_it_came():
    record = logging.LogRecord(
        "prometheya", logging.INFO, __file__, 1, "%s × %d", ("3S4P", 5), None
    )

    assert _LineBreakFilter().filter(record)
    assert (record.msg, record.args) == ("%s × %d", ("3S4P", 5))


def test_both_app_handlers_carry_the_filter():
    assert file_handler is not None, "logs/ is writable where the suite runs"
    for handler in (file_handler, console_handler):
        assert any(isinstance(f, _LineBreakFilter) for f in handler.filters)
    assert formatter is file_handler.formatter


def test_an_unwritable_log_file_leaves_the_console_instead_of_killing_the_import(
    tmp_path, monkeypatch, capsys
):
    # «M2-20i»: the plant's logs folder was made by root and the process is now
    # uid 1000. Raised at import, that was the backend refusing to start.
    def refuse(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(logger_module, "RotatingFileHandler", refuse)

    assert logger_module.file_handler_for(tmp_path / "logs") is None
    assert "logging to stdout only" in capsys.readouterr().err


def test_the_modules_that_named_their_logger_by_module_reach_the_app_handlers():
    """A logger outside «prometheya» had no handler: its lines never reached app.log."""
    for module in (print_agent, order_reads, payments, print_agent_service, scan_write_off):
        assert module.logger.name.startswith("prometheya."), module.__name__
