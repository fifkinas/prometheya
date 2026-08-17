"""
Outbound Telegram: retries, and the one file the plant cannot afford to lose.

Every notification the factory gets arrives through `telegram_service.send_message`
-- except that for a long time the scheduled ones did not. `_notify_foremen` in
scheduler_service had its own single-attempt POST, so the messages nobody is
waiting at a screen for, including the evening export sent as a file when Google
Drive is unreachable, were the ones with no second chance.
"""

import httpx
import pytest

import services.telegram_service as tg

# These tests replace httpx inside telegram_service, so nothing reaches the
# network -- and they need the real send_message, which the global guard in
# conftest otherwise stubs out.
pytestmark = pytest.mark.own_transport


REPORT = ("zvit.xlsx", b"PK\x03\x04 not really a spreadsheet", "application/vnd.ms-excel")


class FakeTransport:
    """Answers with a prepared sequence of status codes and records the requests."""

    def __init__(self, *statuses: int):
        self.statuses = list(statuses)
        self.requests: list[httpx.Request] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def post(self, url, **kwargs):
        request = httpx.Request(
            "POST", url, **{k: v for k, v in kwargs.items() if k in ("json", "data")}
        )
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 200
        return httpx.Response(status, request=request)


@pytest.fixture
def telegram(monkeypatch):
    """Replaces the HTTP client and neutralises the backoff sleep."""
    monkeypatch.setattr(tg, "BOT_TOKEN", "test-token")

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(tg.asyncio, "sleep", no_sleep)

    def install(*statuses: int) -> FakeTransport:
        transport = FakeTransport(*statuses)
        # send_message now takes the process-wide client from core.http.
        monkeypatch.setattr(tg.http, "get_client", lambda: transport)
        return transport

    return install


async def test_a_plain_message_goes_to_sendmessage(telegram):
    transport = telegram(200)
    assert await tg.send_message("42", "Зміну закрито") is True
    assert transport.requests[0].url.path.endswith("/sendMessage")


async def test_a_document_goes_to_senddocument_with_the_text_as_caption(telegram):
    transport = telegram(200)
    assert await tg.send_message("42", "Звіт за 7 серпня", document=REPORT) is True
    assert transport.requests[0].url.path.endswith("/sendDocument")


async def test_a_server_error_is_retried(telegram):
    """
    A 5xx or a dropped connection is Telegram's problem, not ours, and a second
    attempt costs nothing. Before the retries existed a blink of the plant's
    connection silently swallowed the notification.
    """
    transport = telegram(503, 200)
    assert await tg.send_message("42", "Зміну закрито") is True
    assert len(transport.requests) == 2


async def test_rate_limiting_is_retried(telegram):
    transport = telegram(429, 200)
    assert await tg.send_message("42", "Зміну закрито") is True
    assert len(transport.requests) == 2


async def test_a_document_is_retried_too(telegram):
    """
    The case this matters most for. When Drive is down, this file *is* the daily
    report -- and it used to be sent by the one code path with no retry at all.
    The body is bytes rather than a stream precisely so a second attempt can send
    the same content.
    """
    transport = telegram(500, 200)
    assert await tg.send_message("42", "Звіт", document=REPORT) is True
    assert len(transport.requests) == 2


async def test_a_client_error_is_not_retried(telegram, monkeypatch):
    """
    A 400 means the request is wrong, and a 403 means the bot is blocked. Sending
    it again three times just delays the failure and hammers the API.
    """

    async def ignore_error(*_args, **_kwargs):
        return None

    monkeypatch.setattr(tg, "handle_tg_error", ignore_error)
    transport = telegram(400)
    assert await tg.send_message("42", "Зміну закрито") is False
    assert len(transport.requests) == 1


async def test_giving_up_after_the_attempt_limit(telegram):
    transport = telegram(503, 503, 503, 503, 503)
    assert await tg.send_message("42", "Зміну закрито") is False
    assert len(transport.requests) == tg.TG_MAX_ATTEMPTS


async def test_no_token_means_no_request_at_all(telegram, monkeypatch):
    transport = telegram(200)
    monkeypatch.setattr(tg, "BOT_TOKEN", None)
    assert await tg.send_message("42", "Зміну закрито") is False
    assert transport.requests == []


# --------------------------------------------------------------------------
# Link buttons Telegram will actually accept
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "frontend_url,expected",
    [
        ("https://svarog.net.ua", "https://svarog.net.ua/x"),
        ("https://svarog.net.ua/", "https://svarog.net.ua/x"),
        ("http://93.184.216.34:3000", "http://93.184.216.34:3000/x"),
        ("http://192.168.0.109:3000", None),
        ("http://10.0.0.5", None),
        ("http://172.16.4.4", None),
        ("http://127.0.0.1:3000", None),
        ("http://localhost:3000", None),
        ("http://203.0.113.7", None),  # TEST-NET-3, not routable either
        ("", None),
        ("not a url", None),
    ],
)
def test_only_a_reachable_address_becomes_a_button(monkeypatch, frontend_url, expected):
    """
    Telegram validates inline-button URLs and answers BUTTON_URL_INVALID for a
    private or loopback host — refusing the WHOLE message, not just the one
    button. A hostname that is not an IP literal is trusted: second-guessing
    DNS here would break the production domain.
    """
    monkeypatch.setattr(tg, "FRONTEND_URL", frontend_url)
    assert tg.public_button_url("/x") == expected


@pytest.mark.db
async def test_the_shift_notification_keeps_its_reject_button_without_a_public_url(
    monkeypatch, make_worker
):
    """
    The report link and the «Відхилити» button used to share one keyboard, so
    a refused link took the reject button — and the entire notification — with
    it. Every closed shift went unannounced and nobody knew why.
    """
    monkeypatch.setattr(tg, "FRONTEND_URL", "http://192.168.0.109:3000")
    sent: list[tuple[str, dict | None]] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        sent.append((text, reply_markup))
        return True

    monkeypatch.setattr(tg, "send_message", record)
    monkeypatch.setattr(tg, "BOT_TOKEN", "test-token")
    admin = await make_worker("super_admin", tg_chat_id="1000042")

    await tg.notify_admins_about_shift("Іван Петренко", 77, None, [admin])

    assert len(sent) == 1, "the notification must still go out"
    text, markup = sent[0]
    buttons = [b for row in markup["inline_keyboard"] for b in row]
    assert all("url" not in b for b in buttons), "a refused URL would kill the whole message"
    assert buttons[0]["callback_data"] == "reject_shift_77"
    assert "/read-only-shift/77" in text, "the link belongs in the text, where it is not validated"


@pytest.mark.db
async def test_the_shift_notification_ships_the_link_button_when_it_can(monkeypatch, make_worker):
    monkeypatch.setattr(tg, "FRONTEND_URL", "https://svarog.net.ua")
    sent: list[dict] = []

    async def record(chat_id, text, *, reply_markup=None, **kwargs):
        sent.append(reply_markup)
        return True

    monkeypatch.setattr(tg, "send_message", record)
    monkeypatch.setattr(tg, "BOT_TOKEN", "test-token")
    admin = await make_worker("super_admin", tg_chat_id="1000043")

    await tg.notify_admins_about_shift("Іван Петренко", 77, None, [admin])

    buttons = [b for row in sent[0]["inline_keyboard"] for b in row]
    assert buttons[0]["url"] == "https://svarog.net.ua/read-only-shift/77"
    assert buttons[1]["callback_data"] == "reject_shift_77"


async def test_scheduled_notifications_go_through_the_retrying_sender():
    """
    Structural, because the property cannot be expressed as behaviour: nothing
    stops someone writing a fresh `httpx.AsyncClient` inside scheduler_service,
    and the result would be a notification path that silently loses messages
    again. The give-away is a Telegram URL built in that module.
    """
    import inspect

    from services import (
        backup_job,
        conflict_watch,
        export_job,
        scheduler_service,
        shift_cleanup,
        stock_prediction,
    )

    for module in (
        scheduler_service,
        export_job,
        conflict_watch,
        shift_cleanup,
        stock_prediction,
        backup_job,
    ):
        source = inspect.getsource(module)
        assert "api.telegram.org" not in source, (
            f"{module.__name__} is talking to Telegram directly again -- send it "
            "through telegram_service.send_message, which retries"
        )


async def test_broadcast_goes_through_the_retrying_sender():
    """Same structural property for the management broadcast (ledger A-19):
    its own httpx client had one attempt, no raise_for_status — a refused send
    vanished without a log line — and it bypassed the conftest stub guarding
    the live bot token."""
    import inspect

    from services import broadcast_service

    source = inspect.getsource(broadcast_service)
    assert "api.telegram.org" not in source, (
        "broadcast_service is talking to Telegram directly again -- send it "
        "through telegram_service.send_message, which retries"
    )


@pytest.mark.db
async def test_broadcast_reaches_every_foreman_and_escapes_the_text(db, make_worker, monkeypatch):
    from services import broadcast_service

    # Distinct chat ids: the dev database may already hold foremen, so the
    # assertions are membership-based, never absolute counts.
    foreman = await make_worker("sub_admin", tg_chat_id="chat-visible")
    await make_worker("shift_supervisor", tg_chat_id="chat-hidden", is_hidden=True)
    await make_worker("worker")  # no Telegram spam for ordinary workers

    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr(broadcast_service.telegram_service, "send_message", record)

    delivered = await broadcast_service.send_telegram_broadcast("Директор", "<script> увага", db)

    chats = [chat for chat, _ in sent]
    assert delivered == len(sent)
    assert foreman.tg_chat_id in chats
    assert "chat-hidden" not in chats

    # parse_mode="HTML" + user text means escaping is load-bearing.
    message = next(text for chat, text in sent if chat == "chat-visible")
    assert "&lt;script&gt;" in message
