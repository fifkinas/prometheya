"""«К-N17»: what a person is told about, and what they may switch off.

The defect this item answers is not a bug in any one emitter. Every audience in
the plant was derived from a right and from nothing else, so the notice about a
saved report reached every `VIEW_ALL_LOGS` holder every time — and people
answered the only way they could, by muting the bot at the phone, which takes
the 2FA message and the backup alarm down with it.

What these tests pin is therefore the part that has to be true whatever the
catalogue grows into:

- «лише важливі» stops the ROUTINE kinds and nothing else;
- «вимкнено» is not a lie — the security set, the answer to your own request,
  your own shift closed for you and a failed background job still arrive;
- a kind that never reaches somebody cannot be muted by them, and neither can
  one nobody is allowed to mute;
- the emitters actually run the filter. Several are exercised end to end
  rather than trusted, because a filter nobody calls is the failure mode this
  whole item would be silently wearing;
- an alarm is never carried by a kind somebody may switch off. `export_done`
  and `export_failed` were one kind until 12.09.2026, so declining the evening
  notice also stopped the message saying the upload had FAILED — with the
  day's only off-Drive copy of the paperwork attached to it.

Every `sent_by` name in the catalogue is RESOLVED here too. It is the column
that makes the audit checkable instead of merely believable, and nine of those
names pointed at nothing until the day this test was written.

`backup_ok` gets a test of its own: the plan pins it to MANAGE_SYSTEM holders,
never a foreman, and that is the one row where «who is even offered this» was
already correct in the code and must not drift.
"""

import os
from importlib import import_module

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks

from core.notification_kinds import IMPORTANT, NOTIFICATION_KINDS, kind
from database.models import WorkerNotificationPrefs, WorkerRequest
from services import notification_prefs

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

PREFS = "/api/v1/auth/notification-prefs"

# Everything that arrives however the switches are set. The list is written out
# rather than derived from the catalogue on purpose: if a later release makes
# one of these mutable, this file has to be the thing that objects.
NEVER_SILENCED = (
    "login_2fa",
    "login_alarm",
    "password_reset",
    "password_change_failed",
    "worker_request_answer",
    "shift_closed_for_you",
    "job_failed",
    # Owner, 12.09.2026. It carries the day's only off-Drive copy of the
    # timesheet, and the evening it matters is the evening nobody expects it.
    "export_failed",
    # «Р-25», 03.10.2026: the answer to one's own upload — «оброблено» or the
    # refusal — after minutes of waiting on it.
    "model_processed",
)


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_ui_settings.py: both routes go through the rate limiter, so
    this file dirties the module-level pool and the next file would open on
    connections bound to a closed loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _prefer(db, worker, mode: str, muted=()) -> None:
    """Write somebody's preference straight in, the way the plant will have it."""
    db.add(WorkerNotificationPrefs(worker_id=worker.id, mode=mode, muted_kinds=list(muted)))
    await db.flush()


# --------------------------------------------------------------------------
# The rule
# --------------------------------------------------------------------------


async def test_an_account_that_never_opened_the_tab_hears_everything(db, make_worker):
    """No row is the ordinary state. The day this landed, nothing changed."""
    boss = await make_worker("super_admin", tg_chat_id="7100001")

    assert await notification_prefs.read(db, boss.id) == {"mode": "all", "muted_kinds": []}
    assert await notification_prefs.filter_chats(db, "backup_ok", [boss]) == {"7100001"}


async def test_important_stops_the_routine_kinds_and_nothing_else(db, make_worker):
    boss = await make_worker("super_admin", tg_chat_id="7100002")
    await _prefer(db, boss, "important")

    assert await notification_prefs.filter_chats(db, "component_down", [boss]) == {"7100002"}
    assert await notification_prefs.filter_chats(db, "backup_ok", [boss]) == set()


async def test_off_still_delivers_what_can_never_be_muted(db, make_worker):
    """«Вимкнено» must not be able to silence the account's own security.

    The muted list here names those kinds as well, which the route refuses to
    write — a row edited by hand in psql is the shape this guards against.
    """
    boss = await make_worker("super_admin", tg_chat_id="7100003")
    await _prefer(db, boss, "off", muted=NEVER_SILENCED)

    for code in NEVER_SILENCED:
        assert await notification_prefs.filter_chats(db, code, [boss]) == {"7100003"}, code

    assert await notification_prefs.filter_chats(db, "component_down", [boss]) == set()
    assert await notification_prefs.filter_chats(db, "backup_ok", [boss]) == set()


async def test_one_kind_can_be_switched_off_without_touching_the_rest(db, make_worker):
    """The owner's own case: the shift notices quiet, everything else as it was."""
    boss = await make_worker("super_admin", tg_chat_id="7100004")
    await _prefer(db, boss, "all", muted=["shift_submitted"])

    assert await notification_prefs.filter_chats(db, "shift_submitted", [boss]) == set()
    assert await notification_prefs.filter_chats(db, "export_done", [boss]) == {"7100004"}


async def test_a_senior_cannot_silence_the_announcement_and_a_foreman_can(db, make_worker):
    """The owner, 12.09.2026, overruling the recommendation to fix it for all.

    Both people are in the audience and always were: `send_telegram_broadcast`
    addresses SUBMIT_REPORTS holders, which «Старший» has held since
    28.08.2026. So this is a rule about who may DECLINE the announcement, not
    about who receives it — the senior's «вимкнено» plus a mute by name is the
    strongest refusal the screen can express, and it still reaches him.
    """
    senior = await make_worker("senior", tg_chat_id="7100060")
    foreman = await make_worker("sub_admin", tg_chat_id="7100061")
    await _prefer(db, senior, "off", muted=["broadcast"])
    await _prefer(db, foreman, "all", muted=["broadcast"])

    kept = await notification_prefs.filter_chats(db, "broadcast", [senior, foreman])

    assert kept == {"7100060"}


async def test_the_rank_rule_reaches_only_the_kind_that_carries_it(db, make_worker):
    """A senior's other switches are untouched — the ladder is not a second
    «вимкнено» that management can overrule kind by kind."""
    senior = await make_worker("senior", tg_chat_id="7100062")
    await _prefer(db, senior, "all", muted=["draft_reminder"])

    assert await notification_prefs.filter_chats(db, "draft_reminder", [senior]) == set()
    assert await notification_prefs.filter_chats(db, "broadcast", [senior]) == {"7100062"}


async def test_a_chat_id_belonging_to_nobody_is_kept(db, make_worker):
    """An unreadable row must not turn into silence — see `filter_chat_ids`."""
    await make_worker("super_admin", tg_chat_id="7100005")

    kept = await notification_prefs.filter_chat_ids(db, "day_unlocked", {"no-such-chat"})

    assert kept == {"no-such-chat"}


def test_every_kind_that_cannot_be_muted_is_an_important_one():
    """Structural: «вимкнено» keeps the important messages, so a routine kind
    nobody may switch off would be a row that can never be justified."""
    codes = [entry.code for entry in NOTIFICATION_KINDS]
    assert len(codes) == len(set(codes)), "два записи каталогу з однаковим кодом"

    for entry in NOTIFICATION_KINDS:
        if not entry.mutable:
            assert entry.importance == IMPORTANT, entry.code


def test_the_model_answer_is_offered_to_nobody_and_reaches_the_uploader():
    """«Р-25»: the `post_deletion_decided` shape. Offered to no right, so it is
    no switch on anybody's tab; sent straight to the person who uploaded."""
    entry = kind("model_processed")

    assert entry is not None
    assert (entry.importance, entry.offered_to, entry.mutable) == (IMPORTANT, None, False)
    assert entry.sent_by == "model_worker._tell_the_uploader"


def test_every_sent_by_name_resolves_to_a_real_function():
    """Structural: the audit column has to be re-runnable, or it is decoration.

    `sent_by` is the only thing that lets the next person check the catalogue
    against the code instead of believing it. Nine of these names had been
    written from memory and resolved to nothing until 12.09.2026, which is
    worse than no column at all — a grep that finds nothing cannot be told
    apart from an emitter somebody deleted.
    """
    # The bot composes three of these messages and refuses to import without a
    # token. In the container the real one is already in the environment and
    # setdefault leaves it alone; nothing in this test sends anything.
    os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

    for entry in NOTIFICATION_KINDS:
        for reference in entry.sent_by.split(","):
            module_name, _, function_name = reference.strip().rpartition(".")
            try:
                module = import_module(f"services.{module_name}")
            except ModuleNotFoundError:
                # The top-level modules — the bot is the only one today.
                module = import_module(module_name)
            assert hasattr(module, function_name), f"{entry.code}: {reference.strip()}"


# --------------------------------------------------------------------------
# The routes
# --------------------------------------------------------------------------


async def test_the_backup_notice_is_offered_only_where_manage_system_is_held(
    client, make_worker, auth_cookie
):
    """Never a foreman. True of the emitter already; the catalogue pins it."""
    foreman = await make_worker("sub_admin", tg_chat_id="7100010")
    boss = await make_worker("super_admin", tg_chat_id="7100011")

    for person, offered in ((foreman, False), (boss, True)):
        answer = await client.get(PREFS, headers=auth_cookie(person))

        assert answer.status_code == 200, answer.text
        eligible = {k["code"]: k["eligible"] for k in answer.json()["kinds"]}
        assert eligible["backup_ok"] is offered
        # The security set is everybody's, whatever their bundle holds.
        assert eligible["login_2fa"] is True


async def test_a_kind_that_never_reaches_this_person_cannot_be_muted(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin", tg_chat_id="7100012")

    answer = await client.put(
        PREFS, json={"muted_kinds": ["backup_ok"]}, headers=auth_cookie(foreman)
    )

    assert answer.status_code == 400, answer.text
    assert "не надходить" in answer.json()["detail"]


async def test_a_kind_nobody_may_mute_is_refused_by_name(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="7100013")

    answer = await client.put(PREFS, json={"muted_kinds": ["login_2fa"]}, headers=auth_cookie(boss))

    assert answer.status_code == 400, answer.text
    detail = answer.json()["detail"]
    assert "Підтвердження входу" in detail
    assert "не можна вимкнути" in detail


async def test_a_senior_is_refused_the_announcement_switch_and_told_who_holds_it(
    client, make_worker, auth_cookie
):
    """The refusal names the kind and the rule, so «чому мені не дають» is
    answered on the screen rather than by asking the director."""
    senior = await make_worker("senior", tg_chat_id="7100063")

    answer = await client.put(
        PREFS, json={"muted_kinds": ["broadcast"]}, headers=auth_cookie(senior)
    )

    assert answer.status_code == 400, answer.text
    detail = answer.json()["detail"]
    assert "Повідомлення від керівництва" in detail
    assert "бригадир і вище" in detail


async def test_a_foreman_may_switch_the_announcement_off(client, make_worker, auth_cookie):
    """The other half of the owner's rule, and the reason it is a rank and not
    a flag: the same kind, saved without complaint, one step up the ladder."""
    foreman = await make_worker("sub_admin", tg_chat_id="7100064")

    answer = await client.put(
        PREFS, json={"muted_kinds": ["broadcast"]}, headers=auth_cookie(foreman)
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["prefs"]["muted_kinds"] == ["broadcast"]


async def test_the_catalogue_answers_one_switch_differently_by_rank(
    client, make_worker, auth_cookie
):
    """`mutable` stopped being a property of the kind alone on 12.09.2026.

    The screen draws a fixed switch the way it always did; what it may not do
    is tell a senior «завжди надходить» about a message his own foreman can
    switch off, which is what `mutable_note` is for.
    """
    senior = await make_worker("senior", tg_chat_id="7100065")
    foreman = await make_worker("sub_admin", tg_chat_id="7100066")

    seen = {}
    for person in (senior, foreman):
        answer = await client.get(PREFS, headers=auth_cookie(person))
        assert answer.status_code == 200, answer.text
        seen[person.id] = {k["code"]: k for k in answer.json()["kinds"]}

    assert seen[senior.id]["broadcast"]["mutable"] is False
    assert seen[senior.id]["broadcast"]["mutable_note"] == "вимикає лише бригадир і вище"
    assert seen[foreman.id]["broadcast"]["mutable"] is True
    assert seen[foreman.id]["broadcast"]["mutable_note"] == ""
    # Nobody's to decline at any rank, and the screen says so in its own words.
    assert seen[foreman.id]["export_failed"]["mutable"] is False
    assert seen[foreman.id]["export_failed"]["mutable_note"] == ""


async def test_an_unknown_code_is_refused_rather_than_stored(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="7100014")

    answer = await client.put(
        PREFS, json={"muted_kinds": ["nothing_like_this"]}, headers=auth_cookie(boss)
    )

    assert answer.status_code == 400, answer.text
    assert "Невідоме сповіщення" in answer.json()["detail"]


async def test_the_mode_and_the_list_are_saved_without_erasing_each_other(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="7100015")

    first = await client.put(PREFS, json={"muted_kinds": ["backup_ok"]}, headers=auth_cookie(boss))
    assert first.status_code == 200, first.text
    assert first.json()["prefs"] == {"mode": "all", "muted_kinds": ["backup_ok"]}

    second = await client.put(PREFS, json={"mode": "important"}, headers=auth_cookie(boss))
    assert second.status_code == 200, second.text
    assert second.json()["prefs"] == {"mode": "important", "muted_kinds": ["backup_ok"]}


async def test_a_mode_this_server_does_not_know_is_refused(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="7100016")

    answer = await client.put(PREFS, json={"mode": "колись"}, headers=auth_cookie(boss))

    assert answer.status_code == 400, answer.text
    assert "Режим сповіщень" in answer.json()["detail"]


# --------------------------------------------------------------------------
# The emitters. Three real ones, because a filter nobody calls is the defect.
# --------------------------------------------------------------------------


async def test_the_shift_notice_skips_whoever_turned_it_off(db, make_worker, make_shift):
    """`shift_submitted` — the noise the owner named on 11.09.2026."""
    from services import foreman_service

    foreman = await make_worker("sub_admin", tg_chat_id="7100020")
    listening = await make_worker("hr", tg_chat_id="7100021")
    quiet = await make_worker("super_admin", tg_chat_id="7100022")
    await _prefer(db, quiet, "all", muted=["shift_submitted"])
    shift = await make_shift(foreman, status="closed")

    tasks = BackgroundTasks()
    await foreman_service._notify_other_admins(db, foreman, shift, tasks)

    told = {w.tg_chat_id for w in tasks.tasks[0].args[3]}
    assert told == {listening.tg_chat_id}


async def test_the_broadcast_reaches_only_the_phones_that_still_want_it(db, make_worker):
    """`broadcast` — and the count it returns is what the director is shown."""
    from services.broadcast_service import send_telegram_broadcast

    await make_worker("sub_admin", tg_chat_id="7100030")
    quiet = await make_worker("sub_admin", tg_chat_id="7100031")
    await _prefer(db, quiet, "off")

    delivered = await send_telegram_broadcast("Директор", "Завтра зміна о 8:00", db)

    assert delivered == 1


async def test_the_office_notice_skips_whoever_asked_for_important_only(
    db, make_worker, monkeypatch
):
    """`worker_request_new` is routine, so «лише важливі» is enough to stop it."""
    from services import worker_requests

    payroll = await make_worker("hr", tg_chat_id="7100040")
    boss = await make_worker("super_admin", tg_chat_id="7100041")
    await _prefer(db, boss, "important")

    sent: list[set] = []

    async def capture(chat_ids, text, document=None, **kwargs):
        sent.append(set(chat_ids))

    monkeypatch.setattr(worker_requests, "notify_chats", capture)

    ask = WorkerRequest(worker_id=payroll.id, worker_name="Тест Тестович", kind="payout")
    await worker_requests._tell_the_office(db, ask)
    await worker_requests.wait_for_notifications()

    assert sent == [{payroll.tg_chat_id}]


async def test_muting_the_evening_notice_does_not_silence_the_export_alarm(db, make_worker):
    """`export_done` and `export_failed` are two kinds for one reason.

    `_notify_export_result` has three branches and only the first means the
    file reached Drive; the other two ATTACH the workbook precisely because it
    did not. While one routine kind fed all three, switching off the evening
    notice took the alarm — and the only copy of the day's paperwork that
    exists off Drive — down with it, which is the defect this whole item
    exists to remove, one level further in.
    """
    from services.export_job import _admin_chat_ids

    quiet = await make_worker("sub_admin", tg_chat_id="7100050")
    await _prefer(db, quiet, "all", muted=["export_done"])

    notice, alarm = await _admin_chat_ids(db)

    assert quiet.tg_chat_id not in notice
    assert quiet.tg_chat_id in alarm


async def test_important_only_keeps_the_export_alarm(db, make_worker):
    """The same trap by way of the mode rather than a named switch."""
    from services.export_job import _admin_chat_ids

    picky = await make_worker("sub_admin", tg_chat_id="7100051")
    await _prefer(db, picky, "important")

    notice, alarm = await _admin_chat_ids(db)

    assert picky.tg_chat_id not in notice
    assert picky.tg_chat_id in alarm


async def test_the_export_alarm_cannot_be_declined_under_its_own_name(db, make_worker):
    """Owner, 12.09.2026: the alarm is never mutable at all.

    Splitting it off «export_done» stopped one mute from taking the other down
    with it, and left the alarm switchable by name — so the person who had
    muted the evening notice out of noise could still, one click later, mute
    the only message that says the day's timesheet exists nowhere but this
    Telegram attachment.
    """
    from services.export_job import _admin_chat_ids

    quiet = await make_worker("sub_admin", tg_chat_id="7100052")
    await _prefer(db, quiet, "off", muted=["export_done", "export_failed"])

    notice, alarm = await _admin_chat_ids(db)

    assert quiet.tg_chat_id not in notice
    assert quiet.tg_chat_id in alarm
