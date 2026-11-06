"""
Outbound Telegram: retries, and the one file the plant cannot afford to lose.

Every notification the factory gets arrives through `telegram_service.send_message`
-- except that for a long time the scheduled ones did not. `_notify_foremen` in
scheduler_service had its own single-attempt POST, so the messages nobody is
waiting at a screen for, including the evening export sent as a file when Google
Drive is unreachable, were the ones with no second chance.
"""

import json

import httpx
import pytest

import services.telegram_service as tg
from core.timeutils import now_kyiv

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
        day_digest,
        export_job,
        scheduler_service,
        stock_prediction,
        unexported_shifts,
    )

    for module in (
        scheduler_service,
        export_job,
        conflict_watch,
        unexported_shifts,
        stock_prediction,
        backup_job,
        day_digest,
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
    await make_worker("super_admin", tg_chat_id="chat-hidden", is_hidden=True)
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


@pytest.mark.db
async def test_a_typed_name_reaches_the_wire_escaped_and_our_own_tags_do_not(
    telegram, db, make_worker
):
    """The whole class of defect, asserted on the bytes that leave the process.

    `send_message` defaults to parse_mode="HTML", so every value a person typed
    is parsed as markup. A bare «<» in a name is not an attempt at anything —
    and Telegram answers 400 can't-parse-entities, which is the one status
    `send_message` deliberately never retries. The conflict warning is the
    sharpest case: it is the last thing foremen hear before 18:00 resolves the
    disagreement against them, and it went out unescaped.

    The composition is the real one — `_conflict_details` builds the per-person
    lines and `_warn_involved_foremen` wraps and sends them — so this fails if
    anybody puts a raw name back.
    """
    from services import conflict_watch

    transport = telegram(200)
    foreman = await make_worker(
        "sub_admin", full_name="Бригадир <Тест> & Син", tg_chat_id="1000901"
    )
    other_id = foreman.id + 10_000

    def mark(present, reason, foreman_name):
        return {
            "is_present": present,
            "hours": 8 if present else 0,
            "minutes": 0,
            "absence_reason": reason,
            "foreman_name": foreman_name,
            "is_auto": False,
            "locked_at": None,
        }

    lines, _ = conflict_watch._conflict_details(
        {
            1: {
                "name": "Робітник <Іванов> & Ко",
                "marks": {
                    foreman.id: mark(True, None, foreman.full_name),
                    other_id: mark(False, "sick", "Інший <Бригадир>"),
                },
            }
        }
    )

    await conflict_watch._warn_involved_foremen(db, lines, {foreman.id})

    assert transport.requests, "the warning has to go out at all"
    body = json.loads(transport.requests[0].content)
    text = body["text"]

    assert body["parse_mode"] == "HTML", "escaping only matters because of this"
    # Every character that costs a 400, in a name and in a foreman's name.
    assert "Робітник &lt;Іванов&gt; &amp; Ко" in text
    assert "Бригадир &lt;Тест&gt; &amp; Син" in text
    assert "Інший &lt;Бригадир&gt;" in text
    assert "<Іванов>" not in text, "an unescaped «<» is the 400 this test exists for"
    # Our own markup is written outside the escaping and must survive it — the
    # bold that makes the name findable, and the headline the foremen look for.
    assert "<b>Робітник &lt;Іванов&gt; &amp; Ко</b>" in text
    assert "<b>КРИТИЧНА УВАГА! РОЗБІЖНОСТІ У ЗВІТАХ!</b>" in text
    # The hours are the server's own arithmetic and are not wrapped — noise.
    assert "Присутній (8г 0хв)" in text


# --------------------------------------------------------------------------
# Who is told, and how that audience is chosen.
#
# Both shift-submitted notices named their audience with a literal
# `system_role.in_(["sub_admin", "super_admin"])`. A hand-kept list cannot see
# a bundle a director builds at runtime, and this one had also been leaving the
# DIRECTOR out of a notice about the plant's own paperwork — nobody noticed,
# because a wrong audience looks exactly like a right one from outside.
#
# The owner, 21.08.2026: «оповещения о сданных отчётах hr».
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_the_shift_notice_is_addressed_by_right_not_by_role_code(db, make_worker):
    from core.permissions import Permission
    from services.role_service import workers_with_permission

    hr = await make_worker("hr", tg_chat_id="chat-hr")
    director = await make_worker("super_admin", tg_chat_id="chat-director")
    foreman = await make_worker("sub_admin", tg_chat_id="chat-foreman")
    await make_worker("worker", tg_chat_id="chat-worker")

    told = await workers_with_permission(db, Permission.VIEW_ALL_LOGS)
    chats = {w.tg_chat_id for w in told}

    assert hr.tg_chat_id in chats, "HR бачить явку всіх — отже, і звіт її стосується"
    assert director.tg_chat_id in chats, "директор не отримував це оповіщення взагалі"
    assert foreman.tg_chat_id in chats
    assert "chat-worker" not in chats


@pytest.mark.db
async def test_nobody_is_told_who_cannot_be_reached_or_should_not_be_seen(db, make_worker):
    from core.permissions import Permission
    from services.role_service import workers_with_permission

    submitter = await make_worker("sub_admin", tg_chat_id="chat-submitter")
    await make_worker("sub_admin", tg_chat_id="chat-stealth", is_hidden=True)
    await make_worker("sub_admin", tg_chat_id="chat-gone", archived_at=now_kyiv())
    await make_worker("sub_admin", tg_chat_id=None)

    told = await workers_with_permission(db, Permission.VIEW_ALL_LOGS, exclude_id=submitter.id)
    chats = {w.tg_chat_id for w in told}

    # Stealth promises «розсилки» among what it hides, and this was the notice
    # that ignored it until 19.08.2026: a hidden foreman's phone buzzed on
    # every submitted shift.
    assert "chat-stealth" not in chats
    assert "chat-gone" not in chats, "той, хто звільнився у березні, не в цьогорічному списку"
    assert None not in chats
    assert submitter.tg_chat_id not in chats, "автор звіту не оповіщає сам себе"


def test_the_shift_notices_no_longer_carry_a_hand_kept_role_list():
    """Structural, because the defect was invisible from outside: the list
    looked like an audience and was in fact a guess that had gone stale."""
    import inspect

    from services import foreman_service

    source = inspect.getsource(foreman_service)
    assert 'system_role.in_(["' not in source, (
        "foreman_service is picking its audience from a literal role list "
        "again -- use workers_with_permission, or supervisor_roles(), which "
        "both follow the access map rather than a guess about it"
    )


@pytest.mark.db
async def test_a_new_post_is_announced_to_whoever_keeps_the_dictionary(db, make_worker):
    """The owner, 21.08.2026: «когда бригадир добавит специальность hr».

    Until now the only trace of a new post was a line in the audit log, which
    nobody opens hourly — and the person who registers everybody onto posts is
    exactly the person a post appearing out of nowhere concerns.
    """
    import uuid

    from fastapi import BackgroundTasks

    from services import admin_service

    author = await make_worker("super_admin", tg_chat_id="chat-author")
    hr = await make_worker("hr", tg_chat_id="chat-hr")
    await make_worker("sub_admin", tg_chat_id="chat-foreman")

    background = BackgroundTasks()
    name = f"Фрезерувальник {uuid.uuid4().hex[:6]}"
    await admin_service.create_specialization(db, name, author, background)

    assert len(background.tasks) == 1, "оповіщення ставиться у чергу після коміту, один раз"
    task = background.tasks[0]
    chats, text = task.args[0], task.args[1]

    assert hr.tg_chat_id in chats, "довідник веде вона — їй і знати, що він змінився"
    assert "chat-foreman" not in chats, "бригадир посад не веде"
    assert author.tg_chat_id not in chats, "автор і так знає"
    assert name in text
    assert author.full_name in text


@pytest.mark.db
async def test_a_post_added_by_the_only_keeper_notifies_nobody(db, make_worker):
    # A single-keeper plant is the normal state of a small factory, and an
    # empty audience must mean no task rather than a send to nobody.
    import uuid

    from fastapi import BackgroundTasks

    from services import admin_service

    author = await make_worker("super_admin", tg_chat_id="chat-alone")

    background = BackgroundTasks()
    await admin_service.create_specialization(
        db, f"Шліфувальник {uuid.uuid4().hex[:6]}", author, background
    )

    assert background.tasks == []


# --------------------------------------------------------------------------
# Recipient lists, part two: the remaining hand-kept ones, and the difference
# between a mailing and an alarm.
#
# Audit 26.08.2026, finding M-7. The shift notice was fixed in August; four
# other lists were not, and a fifth turned up while fixing them:
#
#   telegram_service.admin_chat_ids   — every scheduler alarm
#   stealth_expiry                    — «стелс закінчився»
#   broadcast_service                 — the management announcement
#   auth_bot (appeals)                — tested in test_auth_bot.py
#   export_job._admin_chat_ids        — the evening export result
#
# Each named its audience with a literal role code, which in a system where
# the owner builds bundles at runtime is a guess about the access map rather
# than a reading of it. Swapping in `workers_with_permission` also raised a
# question the old queries never had to answer: does stealth apply to an
# ALARM? It does not, and `skip_hidden=False` is where that is decided.
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_stealth_keeps_somebody_out_of_a_mailing_and_not_out_of_an_alarm(db, make_worker):
    """Stealth promises «розсилки» among what it hides. It does not promise to
    excuse a director from being told that the nightly export crashed."""
    from core.permissions import Permission
    from services.role_service import workers_with_permission

    hidden = await make_worker("super_admin", tg_chat_id="chat-hidden-boss", is_hidden=True)

    mailed = await workers_with_permission(db, Permission.MANAGE_SYSTEM)
    alarmed = await workers_with_permission(db, Permission.MANAGE_SYSTEM, skip_hidden=False)

    assert hidden.tg_chat_id not in {w.tg_chat_id for w in mailed}
    assert hidden.tg_chat_id in {w.tg_chat_id for w in alarmed}


@pytest.mark.db
async def test_an_alarm_is_still_not_sent_to_somebody_who_has_left(db, make_worker):
    """`skip_hidden=False` lifts exactly one of the three filters. Somebody who
    resigned in March is not on call, and a row with no chat is not a phone."""
    from core.permissions import Permission
    from services.role_service import workers_with_permission

    await make_worker("super_admin", tg_chat_id="chat-resigned", archived_at=now_kyiv())
    await make_worker("super_admin", tg_chat_id=None)

    alarmed = await workers_with_permission(db, Permission.MANAGE_SYSTEM, skip_hidden=False)
    chats = {w.tg_chat_id for w in alarmed}

    assert "chat-resigned" not in chats
    assert None not in chats


@pytest.mark.db
async def test_the_management_broadcast_reaches_a_bundle_that_runs_a_brigade(
    db, make_worker, monkeypatch
):
    """The announcement is for whoever runs a brigade, and a director can make
    a bundle that does without calling it «Бригадир»."""
    import uuid

    from core.permissions import Permission
    from core.role_registry import refresh_roles
    from database.models import Role, RolePermission
    from services import broadcast_service

    code = f"master{uuid.uuid4().hex[:6]}"
    db.add(
        Role(
            code=code,
            label_uk="Тест майстер",
            rank=3,
            display_order=90,
            is_builtin=False,
            is_management=True,
            long_session=False,
        )
    )
    db.add(RolePermission(role_code=code, permission_code=Permission.SUBMIT_REPORTS.value))
    await db.flush()
    await refresh_roles(db)

    await make_worker(code, tg_chat_id="chat-new-bundle")
    await make_worker("worker", tg_chat_id="chat-plain-worker")

    sent: list[tuple[str, str]] = []

    async def record(chat_id, text, **kwargs):
        sent.append((str(chat_id), text))
        return True

    # `tg` is the module broadcast_service calls through, and this file turns
    # off the suite-wide stub (own_transport) -- so the guard against reaching
    # the factory's live bot has to be put back by hand here.
    monkeypatch.setattr(tg, "send_message", record)
    delivered = await broadcast_service.send_telegram_broadcast("Директор", "Збір", db)

    chats = {chat for chat, _ in sent}
    assert "chat-new-bundle" in chats, "тримає право — отже, у списку"
    assert "chat-plain-worker" not in chats
    assert delivered == len(sent)


def test_no_recipient_list_is_kept_by_hand_any_more():
    """Structural, and the reason is the same one as for the shift notice: a
    stale audience looks exactly like a correct one from outside. Nothing but
    reading the source catches the next literal being typed in.

    The four background jobs joined this list in «Ж-1b» (05.09.2026), and they
    are the proof that the rule needed a test rather than a habit. All four
    still read `system_role == "super_admin"`, which named two phones — the
    director and the shift supervisor — for as long as those two wore the same
    bundle. «Ж-1b» moved the shift supervisor onto «Керівник зміни», and the
    literal would then have quietly become one phone. The alarm it would have
    taken from him is «СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ», whose own text asks the
    reader to go and close the shift — his job, by the bundle he now wears.
    """
    import inspect

    from services import (
        backup_job,
        broadcast_service,
        conflict_watch,
        day_digest,
        export_job,
        stealth_expiry,
        stock_prediction,
        unexported_shifts,
    )
    from services import telegram_service as telegram_module

    for module in (
        telegram_module,
        stealth_expiry,
        broadcast_service,
        export_job,
        backup_job,
        conflict_watch,
        unexported_shifts,
        stock_prediction,
        day_digest,
    ):
        source = inspect.getsource(module)
        assert 'Worker.system_role.in_(["' not in source, module.__name__
        assert 'Worker.system_role == "' not in source, module.__name__
