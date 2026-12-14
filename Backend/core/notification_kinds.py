"""Every Telegram message this plant sends, named once.

«К-N17» (owner, 11.09.2026). Being sent a notification was a matter of RIGHTS
and of nothing else: an audience was derived from a Permission at each emitter,
and everybody holding that right got every message it carried. That is correct
about eligibility and silent about preference — a foreman who wanted the shift
notices but not the evening draft reminder had no way to say so, so the loud
kinds got muted at the phone and the important ones went quiet beside them.

This file is the catalogue the preference is expressed against. It is written
from an audit of every Telegram send in `Backend/` — `send_message`,
`notify_chats`, `management_chat_ids`, and the bot's own `bot.send_message` —
and `sent_by` on each row names the module and function that composes the
message. `tests/test_notification_prefs.py` RESOLVES every one of those names
and fails if a rename leaves the column pointing at nothing, which is what
makes this an audit rather than a claim about one. The module named is
`services.X`, or the top-level `X` where no such service exists (the bot).

The first pass (11.09.2026) grepped only `send_message(` / `notify_chats(` /
`management_chat_ids(` and therefore read none of `auth_bot.py`, which sends
through telebot as `bot.send_message`. The appeal fan-out — every foreman in
the plant, over one foreman's name — was missed by the very audit meant to
catch it. It and the bot's other messages were added on 12.09.2026, together
with nine `sent_by` names that had been written from memory and resolved to
nothing.

`docs/auth.md` carries the same table in prose.

Four things a row states, and each one is a decision:

* `importance` — «important» survives the «лише важливі» mode, «routine» does
  not. The test of it is whether missing the message costs somebody money, a
  day of work or their account; not whether it is interesting.
* `offered_to` — the Permission that makes a person ELIGIBLE, which is the
  right their audience is derived from at the emitter. `None` means the message
  is about the person themself (a login, an answer to their own ask), so
  everybody is eligible and nobody can be handed somebody else's. A tuple
  («У-2», 02.10.2026) is an audience of several rights, any one of which makes
  a person eligible: an order is news to whoever placed it, whoever runs a
  shift and whoever runs the floor, and those are three keys.
* `mutable` — whether the person may turn it off at all. The never-mutable set
  is what keeps «вимкнено» from being a lie: the security messages, the answer
  to your own request, your shift closed for you while you pressed nothing, a
  background job that failed, and — since 12.09.2026 — the alarm saying the
  day's timesheet never reached Drive. Silence there is indistinguishable from
  calm.
* `mutable_from_rank` — a kind that PART of its audience may decline and the
  rest may not. One row carries it: the owner's decision of 12.09.2026 that a
  senior may not switch off an announcement from management while a foreman
  and everybody above him may. It is the only rule in this file that depends
  on who is asking, which is why `allowed()` takes a rank and the catalogue
  answers `mutable` per person rather than per kind.
* `sent_by` — the module and function that composes it. The audit column.

`offered_to` is the right the audience is DERIVED from, and five emitters
narrow it further by rank («Керівник зміни» and above — the post requests among
them; for the trial question «Груп лідер» and «Керівник зміни») or by being
the subject of the event. Those rows say so in `audience_note`; the emitter still decides
who is written to, and a preference on a kind that never reaches somebody is a
no-op rather than a promise.
"""

from dataclasses import dataclass

from core.permissions import Permission
from core.role_registry import FOREMAN_RANK, SUPERVISOR_RANK

IMPORTANT = "important"
ROUTINE = "routine"


@dataclass(frozen=True)
class NotificationKind:
    """One kind of Telegram message, and the rules that govern it."""

    code: str
    label_uk: str
    importance: str
    offered_to: Permission | tuple[Permission, ...] | None
    mutable: bool
    sent_by: str
    audience_note: str = ""
    # Set only where part of the audience may decline and part may not. None
    # means the kind alone decides, which is every other row. `mutable=False`
    # outranks it: a kind nobody may switch off is not made switchable by rank.
    mutable_from_rank: int | None = None
    # What the screen writes under a switch this person may not move, when the
    # reason is their rank and not the kind. Empty everywhere else — there the
    # screen's own «завжди надходить» is the true sentence.
    mutable_note: str = ""
    # The rank the emitter narrows the audience to, where the screen must know
    # it too («M2-20f»): a holder of the right below this rank is never written
    # to, and a fixed «завжди надходить» on their screen would be a lie.
    offered_from_rank: int | None = None


# The order here is the order the settings screen draws them in: the security
# set first (nobody can change it, and seeing that stated is the point), then
# the shift floor, then the office, then the machine.
NOTIFICATION_KINDS: tuple[NotificationKind, ...] = (
    # ---- The security set. Never mutable, and eligible for everybody: an
    # account is an account whatever its bundle holds.
    NotificationKind(
        code="login_2fa",
        label_uk="Підтвердження входу",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="telegram_service.send_tg_confirmation",
        audience_note="the person signing in",
    ),
    NotificationKind(
        code="login_alarm",
        label_uk="Тривога: невдалі спроби входу",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by=(
            "telegram_service.send_tg_alert, telegram_service.watch_the_day_of_wrong_passwords"
        ),
        audience_note=(
            "the owner of the account somebody is guessing at; MANAGE_SYSTEM holders, "
            "hidden accounts included, past 20 wrong passwords a day"
        ),
    ),
    NotificationKind(
        code="password_reset",
        label_uk="Ваш пароль скинуто",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="admin_roles.reset_worker_password",
        audience_note="the account whose password was reset",
    ),
    # The plan of 11.09.2026 names «password changed/reset» as two things and
    # only the reset was catalogued. These three are the rest of what an
    # account is told about itself: none of them is filtered anywhere, because
    # each goes to one chat and nobody may switch it off — but a reader asking
    # «may I be sure a password change still reaches me?» has to find the
    # answer in the table rather than in the absence of a row.
    NotificationKind(
        code="password_changed",
        label_uk="Ваш пароль змінено",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="admin_roles.change_worker_password",
        audience_note="the account whose password was changed, standing there",
    ),
    # M2-21, F10: a wrong current password on somebody else's change is either a
    # typo or a session testing guesses, and the person is the one who can tell.
    NotificationKind(
        code="password_change_failed",
        label_uk="Невдала спроба змінити ваш пароль",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="admin_roles.change_worker_password",
        audience_note="the account whose current password was guessed wrong",
    ),
    NotificationKind(
        code="password_window",
        label_uk="Вікно для пароля відкрито",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="admin_roles.reopen_first_password_window",
        audience_note="the account given an hour to set its first password",
    ),
    NotificationKind(
        code="account_relinked",
        label_uk="Акаунт прив'язують до іншого чату",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="auth_bot._ask_the_bound_chat, bind_code._ask_the_chat_with_the_say",
        audience_note=(
            "the bound chat, asked to let the second factor move («СК-32»); the "
            "site's bind code asks it the same way (P-197.1)"
        ),
    ),
    # «M2-20f» (03.10.2026): new power anywhere in the plant — rank 4 and up, a
    # key only the top holds, a kiosk password, a view-as session, somebody
    # else's password. Not about the reader's own account, so not offered to
    # everybody: the journal's readers at rank 5 and above, the people who would
    # have to undo it. Never mutable, for the reason the rest of this set is.
    NotificationKind(
        code="security_admin_change",
        label_uk="Нова влада в системі",
        importance=IMPORTANT,
        offered_to=Permission.VIEW_ACTION_LOGS,
        mutable=False,
        sent_by="power_watch.census, power_watch.announce",
        audience_note="VIEW_ACTION_LOGS holders at rank 5 and above, hidden accounts included",
        offered_from_rank=SUPERVISOR_RANK,
    ),
    # «СК-30»: somebody asked to sign in as a worker from a new phone and was
    # refused. An attempt on somebody's identity, so never mutable, and addressed
    # to whoever can forget a device.
    NotificationKind(
        code="new_phone_refused",
        label_uk="Відхилено вхід з нового телефону",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_DEVICES,
        mutable=False,
        sent_by="worker_devices.tell_the_chief",
        audience_note="MANAGE_DEVICES holders, hidden accounts included",
    ),
    # «СК-36»: a chief vouched for a phone in this person's name. About the reader's
    # own account, and the only way they learn of it if the phone is not theirs.
    NotificationKind(
        code="phone_vouched_by_chief",
        label_uk="Керівник підтвердив ваш новий телефон",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="telegram_service.send_phone_vouched",
        audience_note="the person's bound chat, as it stood before the answer",
    ),
    # «СК-35», «СК-39»: a revoke of the phone this chat stood on dropped it, the phone
    # forgetting itself included; a move to the next phone says nothing.
    NotificationKind(
        code="chat_gone_with_phone",
        label_uk="Telegram відв'язано разом із телефоном",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="telegram_service.send_chat_unbound_with_phone",
        audience_note="the chat that was just dropped, in its last message; "
        "the phone that forgot itself gets its own wording",
    ),
    # ---- The shift floor.
    # «ТГ-1»: the person's own table, before the shift and when it changes. Not
    # mutable: the owner's answer to «В-85» is that the message stands and cannot be
    # switched off (05.11.2026).
    NotificationKind(
        code="seat_today",
        label_uk="Ваш стіл на сьогодні",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="seat_notice.notify_seats",
        audience_note="the person the day's plan seats, if they linked Telegram",
    ),
    NotificationKind(
        code="shift_submitted",
        label_uk="Бригадир здав звіт",
        importance=ROUTINE,
        offered_to=Permission.VIEW_ALL_LOGS,
        mutable=True,
        sent_by="foreman_service.close_shift_and_notify, foreman_service._notify_other_admins",
        audience_note="everyone who may see all attendance, except the submitter",
    ),
    NotificationKind(
        code="shift_closed_for_you",
        label_uk="Вашу зміну здали за вас",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="foreman_service.close_shift_and_notify",
        audience_note="the foreman whose day went into the timesheet without him",
    ),
    NotificationKind(
        code="shift_reopened",
        label_uk="Звіт відкликано після вивантаження",
        importance=IMPORTANT,
        offered_to=Permission.OVERRIDE_ATTENDANCE,
        mutable=True,
        sent_by="foreman_service.reopen_shift",
        audience_note="narrowed at the emitter to «Керівник зміни» and above",
    ),
    NotificationKind(
        code="draft_reminder",
        label_uk="Нагадування здати звіт",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="export_job.draft_reminder_to_foremen",
        audience_note="only the foremen who still have a draft at 16:30",
    ),
    NotificationKind(
        code="conflict_warning",
        label_uk="Розбіжності у звітах за день",
        importance=IMPORTANT,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="conflict_watch._warn_involved_foremen,conflict_watch.send_conflict_notice",
        audience_note=(
            "only the foremen who disagree about a person's day -- from the 17:00 "
            "job, or at once when one of them presses «Повідомити про розбіжність»"
        ),
    ),
    NotificationKind(
        code="complaint",
        label_uk="Скарга на ваш звіт",
        importance=IMPORTANT,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="foreman_service.process_complaint",
        audience_note="the author of the report complained about",
    ),
    NotificationKind(
        code="trainee_prompt",
        label_uk="Закінчилось стажування — треба обрати посаду",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="trainee_promotions._tell_the_foremen",
        audience_note="narrowed at the emitter to «Груп лідер» and «Керівник зміни»",
    ),
    # Owner, 12.09.2026, overruling the recommendation that it be fixed for
    # everybody: «старший пайщик» and «старший зварник» must not be able to
    # decline an announcement from management, and a foreman and every rank
    # above him must. Hence a rank and not a flag — see FOREMAN_RANK, which
    # also records what that threshold cannot see on the plant today.
    NotificationKind(
        code="broadcast",
        label_uk="Повідомлення від керівництва",
        importance=IMPORTANT,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        mutable_from_rank=FOREMAN_RANK,
        mutable_note="вимикає лише бригадир і вище",
        sent_by="broadcast_service.send_telegram_broadcast",
        audience_note="everyone who runs a brigade; a senior may not decline it",
    ),
    NotificationKind(
        code="appeal",
        label_uk="Апеляція бригадира",
        importance=IMPORTANT,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="auth_bot.process_appeal_step",
        audience_note="every foreman but the one appealing; the bot, not a service",
    ),
    # ---- The day's paperwork.
    NotificationKind(
        code="export_done",
        label_uk="Табель дня вивантажено",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="export_job._notify_export_result",
        audience_note="the branch that DID reach Drive; the failure is its own kind",
    ),
    # Split out of «export_done» on 12.09.2026. They were one kind and one
    # filtered chat set, so switching off «Табель дня вивантажено» — or merely
    # choosing «Лише важливі» — also stopped the evening alarm saying the
    # upload had FAILED, which carries the only copy of the day's paperwork
    # that exists off Drive. That is the defect this whole item exists to
    # remove (a mute taking an alarm down with it), one level further in.
    NotificationKind(
        code="export_failed",
        label_uk="Помилка вивантаження табеля",
        importance=IMPORTANT,
        offered_to=Permission.SUBMIT_REPORTS,
        # Never mutable, owner 12.09.2026. Splitting it out of «export_done»
        # stopped a mute from taking the alarm down with the notice, but left
        # the alarm switchable by its own name — and it carries the only copy
        # of the day's timesheet that exists off Drive. The evening it matters
        # is the evening nobody is expecting it.
        mutable=False,
        sent_by="export_job._notify_export_result",
        audience_note="the two branches that attach the .xlsx because Drive has no copy",
    ),
    NotificationKind(
        code="day_unlocked",
        label_uk="Табель за день розблоковано",
        importance=IMPORTANT,
        offered_to=Permission.OVERRIDE_ATTENDANCE,
        mutable=True,
        sent_by="director_day_export.reopen_exported_day",
        audience_note="narrowed at the emitter to «Керівник зміни» and above",
    ),
    NotificationKind(
        code="stale_shifts",
        label_uk="Старі зміни без вивантаження",
        importance=ROUTINE,
        offered_to=Permission.OVERRIDE_ATTENDANCE,
        mutable=True,
        sent_by="unexported_shifts.remind_unexported_shifts",
        audience_note="narrowed at the emitter to «Керівник зміни» and above",
    ),
    NotificationKind(
        code="defect_weekly",
        label_uk="Тижневий звіт про брак",
        importance=ROUTINE,
        offered_to=Permission.ACCESS_CONTROL_PANEL,
        mutable=True,
        sent_by="conflict_watch.weekly_defect_report",
        audience_note="the emitter also requires VIEW_ALL_LOGS",
    ),
    # «АВ-3», 06.11.2026: the evening picture of the plant, and on Monday the
    # week's. The weekly defect report's pair of rights, for the same reason:
    # the reader can open every figure it names on «Панель керування».
    NotificationKind(
        code="day_digest",
        label_uk="Підсумок дня і тижня",
        importance=ROUTINE,
        offered_to=Permission.ACCESS_CONTROL_PANEL,
        mutable=True,
        sent_by="day_digest.send_digest",
        audience_note="the emitter also requires VIEW_ALL_LOGS; 18:00 Mon–Sat, Monday 08:00 the week",
    ),
    # ---- The office.
    NotificationKind(
        code="worker_request_new",
        label_uk="Новий запит працівника",
        importance=ROUTINE,
        offered_to=Permission.EXPORT_SALARY,
        mutable=True,
        sent_by="worker_requests._tell_the_office",
        audience_note="whoever opens «Оплати»",
    ),
    # «ЗК-1» (P-180 D9): the two written kinds that are not about pay. «Інше»
    # says nothing but that it came — a lock screen is not the place for
    # somebody's complaint; a bug carries the post, the first 120 characters
    # and the count of files. Files never go to Telegram.
    NotificationKind(
        code="worker_request_other_new",
        label_uk="Нове звернення: інше",
        importance=ROUTINE,
        offered_to=Permission.ANSWER_STAFF_REQUESTS,
        mutable=True,
        sent_by="worker_requests._tell_the_office",
        audience_note="whoever answers «Інше»; no text and no name in the message",
    ),
    NotificationKind(
        code="worker_request_bug_new",
        label_uk="Нове повідомлення про помилку",
        importance=ROUTINE,
        offered_to=Permission.ANSWER_BUG_REPORTS,
        mutable=True,
        sent_by="worker_requests._tell_the_office",
        audience_note="the programmer; the post, 120 characters, the count of files",
    ),
    # «ЗК-1» D5: the request files' volume past 16 GiB, once a day.
    NotificationKind(
        code="request_media_storage_full",
        label_uk="Сховище файлів звернень заповнюється",
        importance=IMPORTANT,
        offered_to=Permission.ANSWER_BUG_REPORTS,
        mutable=True,
        sent_by="request_files.warn_the_programmer",
        audience_note="the programmer, at most once a day from 16 GiB",
    ),
    NotificationKind(
        code="worker_request_answer",
        label_uk="Відповідь на ваш запит",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="worker_requests._tell_the_worker",
        audience_note="the person who asked, and nobody else",
    ),
    NotificationKind(
        code="post_added",
        label_uk="Нова посада у довіднику",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_POSTS,
        mutable=True,
        sent_by="admin_posts.create_specialization",
        audience_note="everyone who keeps the dictionary, except its author",
    ),
    # «Р-16» as amended 25.09.2026: below rank 5 a post is retired by request.
    # The ask is important -- nobody else will answer it, and the asker is
    # waiting -- and the answer is never-mutable, being the answer to the
    # person's own request (the `worker_request_answer` rule).
    NotificationKind(
        code="post_deletion_requested",
        label_uk="Запит на видалення посади",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_POSTS,
        mutable=True,
        sent_by="post_requests._tell_the_deciders",
        audience_note="rank 5 and above who keep the dictionary, except the asker",
    ),
    NotificationKind(
        code="post_deletion_decided",
        label_uk="Рішення щодо вашого запиту про посаду",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="post_requests._tell_the_asker",
        audience_note="the person who asked, and nobody else",
    ),
    NotificationKind(
        code="worker_starts_today",
        label_uk="Сьогодні виходять на роботу",
        importance=ROUTINE,
        offered_to=Permission.REGISTER_WORKERS,
        mutable=True,
        sent_by="employment_dates.unarchive_started",
        audience_note="whoever finishes the card",
    ),
    # «Р-18», owner 20.09.2026: somebody bound to a table has scanned nothing
    # for longer than the threshold in «Столи». Offered to SUBMIT_REPORTS --
    # every MANAGE_PRODUCTION bundle on the plant holds it too, so the switch
    # reaches everybody the notice does -- and narrowed at the emitter by reach:
    # a senior hears about his own trade, a foreman about the plant.
    NotificationKind(
        code="worker_idle",
        label_uk="Людина за столом довго без сканувань",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="idle_watch.notify_idle_workers",
        audience_note="SUBMIT_REPORTS holders by reach, MANAGE_PRODUCTION holders for the plant",
    ),
    # «АВ-1», 06.11.2026: quality that signals itself, at the moment of the
    # defect or the refused scan (`services/quality_alerts.py`). The person and
    # the streak go the idle line's way -- offered to SUBMIT_REPORTS, narrowed
    # by reach at the emitter, never about oneself; the article goes to whoever
    # runs production, because an article's scrap is a material or a design.
    NotificationKind(
        code="quality_person",
        label_uk="Частка браку людини вища за поріг",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="quality_alerts.check_defect",
        audience_note=(
            "SUBMIT_REPORTS holders by reach, MANAGE_PRODUCTION holders for the plant; "
            "once a person a day"
        ),
    ),
    NotificationKind(
        code="quality_article",
        label_uk="Частка браку виробу вища за поріг",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_PRODUCTION,
        mutable=True,
        sent_by="quality_alerts.check_defect",
        audience_note="MANAGE_PRODUCTION holders; once an article a day",
    ),
    NotificationKind(
        code="refusal_streak",
        label_uk="Стіл кілька разів поспіль відмовив у скануванні",
        importance=ROUTINE,
        offered_to=Permission.SUBMIT_REPORTS,
        mutable=True,
        sent_by="quality_alerts.check_streak",
        audience_note=(
            "SUBMIT_REPORTS holders reaching the table's holder, MANAGE_PRODUCTION holders; "
            "a free table: MANAGE_PRODUCTION; once a streak"
        ),
    ),
    # «ДР-1», 26.11.2026 (P-166 D6): the night closed the label runs that
    # stopped half-way and nobody decided -- which table, how many printed,
    # how many numbers were erased because their label never reached paper.
    NotificationKind(
        code="label_runs_closed",
        label_uk="Уночі закрито зупинені запуски друку наклейок",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_PRODUCTION,
        mutable=True,
        sent_by="label_run.close_undecided",
        audience_note="MANAGE_PRODUCTION holders; one message a night, only when a run was closed",
    ),
    # ---- The orders («У-2», 02.10.2026). The owner's «уведомление всем»: the
    # placers, the foremen and the plant hear every order and every correction
    # of one, in words («було → стало»), over the name of who did it. Mutable,
    # because «всем» includes every senior, and a senior who does not want the
    # orders on his phone should be able to say so.
    NotificationKind(
        code="order_placed",
        label_uk="Нове замовлення",
        importance=IMPORTANT,
        offered_to=(
            Permission.MANAGE_ORDERS,
            Permission.SUBMIT_REPORTS,
            Permission.MANAGE_PRODUCTION,
        ),
        mutable=True,
        sent_by="order_service.announce",
        audience_note="MANAGE_ORDERS, SUBMIT_REPORTS or MANAGE_PRODUCTION holders of a senior's "
        "or an office post (`order_service.hears_of_orders`), never the placer",
    ),
    NotificationKind(
        code="order_changed",
        label_uk="Замовлення змінено",
        importance=IMPORTANT,
        offered_to=(
            Permission.MANAGE_ORDERS,
            Permission.SUBMIT_REPORTS,
            Permission.MANAGE_PRODUCTION,
        ),
        mutable=True,
        sent_by="order_service.announce",
        audience_note="the same three rights, never the person who changed it",
    ),
    NotificationKind(
        code="order_shipped",
        label_uk="Замовлення відвантажено",
        importance=ROUTINE,
        offered_to=(
            Permission.MANAGE_ORDERS,
            Permission.SUBMIT_REPORTS,
            Permission.MANAGE_PRODUCTION,
        ),
        mutable=True,
        sent_by="order_service.announce",
        audience_note="the same three rights, never the person who shipped it",
    ),
    NotificationKind(
        code="order_cancelled",
        label_uk="Замовлення скасовано",
        importance=IMPORTANT,
        offered_to=(
            Permission.MANAGE_ORDERS,
            Permission.SUBMIT_REPORTS,
            Permission.MANAGE_PRODUCTION,
        ),
        mutable=True,
        sent_by="order_service.announce",
        audience_note="the same three rights, never the person who cancelled it",
    ),
    # ---- The stock answer of an order («У-6», 02.10.2026): the placers and
    # whoever books the warehouse. Sent on a change of answer only -- into
    # short at a placement or a correction, out of it when an arrival covers
    # the gap -- so a second delivery says nothing.
    NotificationKind(
        code="order_stock_short",
        label_uk="Для замовлення не вистачає комплектуючих",
        importance=IMPORTANT,
        offered_to=(Permission.MANAGE_ORDERS, Permission.VIEW_WAREHOUSE),
        mutable=True,
        sent_by="order_service.announce_stock",
        audience_note="MANAGE_ORDERS or VIEW_WAREHOUSE holders, never the person who placed or changed it",
    ),
    NotificationKind(
        code="order_stock_ok",
        label_uk="Для замовлення тепер вистачає комплектуючих",
        importance=ROUTINE,
        offered_to=(Permission.MANAGE_ORDERS, Permission.VIEW_WAREHOUSE),
        mutable=True,
        sent_by="order_service.recheck_short",
        audience_note="the same two rights, never the person who booked the arrival",
    ),
    # ---- The stations («С-2», 27.09.2026). A transition is a message, never a
    # state: each is sent once per event, and the panel shows the return. The
    # printers go to whoever may attach one; the scanner and the silent PC go
    # to whoever runs the floor, because a table that stops scanning is theirs.
    NotificationKind(
        code="printer_appeared",
        label_uk="Новий принтер на ПК столу",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_PRINTERS,
        mutable=True,
        sent_by="device_inventory.sync_devices",
        audience_note="MANAGE_PRINTERS holders; only a Godex attached to no card",
    ),
    NotificationKind(
        code="printer_lost",
        label_uk="Принтер зник з ПК столу",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_PRINTERS,
        mutable=True,
        sent_by="device_inventory.confirm_lost",
        audience_note="MANAGE_PRINTERS holders; attached printers only, after 30 s absent",
    ),
    NotificationKind(
        code="scanner_lost",
        label_uk="Сканер зник з ПК столу",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_PRODUCTION,
        mutable=True,
        sent_by="device_inventory.confirm_lost",
        audience_note="MANAGE_PRODUCTION holders; rows marked «сканер», never a keyboard",
    ),
    # «АВ-2» (P-78): a dead screen is the programmer's and the director's
    # errand, MANAGE_SYSTEM's; the foreman learns of the person at that table
    # through the idle line (`worker_idle`), not through the machine.
    NotificationKind(
        code="station_offline",
        label_uk="ПК столу не на зв'язку",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="station_watch.watch_stations",
        audience_note="MANAGE_SYSTEM holders; 5 min silent, 06–19 Mon–Sat, once per silence",
    ),
    # «ПГ-1» (P-168 D3): the alert follows the need, not the silence -- a person
    # at a table whose own printer cannot print. The floor's errand as much as
    # the system's, so both rights; one chat is told once.
    NotificationKind(
        code="table_printer_not_ready",
        label_uk="Принтер столу не готовий, а за столом працюють",
        importance=IMPORTANT,
        offered_to=(Permission.MANAGE_SYSTEM, Permission.MANAGE_PRODUCTION),
        mutable=True,
        sent_by=(
            "table_printer_alert.after_seat, table_printer_alert.after_refusal, "
            "table_printer_alert.check_pending, table_printer_alert.check_shift_start"
        ),
        audience_note=(
            "MANAGE_SYSTEM and MANAGE_PRODUCTION holders, one chat once; a seat or a refused "
            "print at a table with its own printer card, queued 5 min and read again by "
            "check_pending (a seat before the shift check is left to the list), once per table "
            "and cause in 2 h; start of shift + 10 min, Mon–Sat, one list a day that marks "
            "each listed table for 2 h"
        ),
    ),
    # «ПГ-6b» (P-175 D13): the table PCs' agents update themselves; a version
    # that did not start (once per PC and version), the halt it causes (once
    # per version) and the end of a rollout (once per version) -- never one
    # message per PC. The system's errand: MANAGE_SYSTEM.
    NotificationKind(
        code="agent_update",
        label_uk="Оновлення агентів ПК столів",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="agent_release.tell",
        audience_note=(
            "MANAGE_SYSTEM holders; a failed version once per PC and version, a halt and "
            "the end of a rollout once per version"
        ),
    ),
    # ---- The warehouse.
    NotificationKind(
        code="warehouse_confirm",
        label_uk="Підтвердіть отримання матеріалу",
        importance=IMPORTANT,
        # Both directions of one button («Ж-4b», 23.10.2026): the storekeeper's
        # issue asks the person who took it; a foreman's own take or return
        # from the phone asks whoever may book the warehouse.
        offered_to=(Permission.SUBMIT_REPORTS, Permission.MANAGE_WAREHOUSE),
        mutable=True,
        sent_by="warehouse_service.process_transaction, foreman_warehouse._tell_the_storekeepers",
        audience_note=(
            "the foreman the storekeeper issued to; MANAGE_WAREHOUSE holders (never the actor) "
            "when a foreman records a take or a return from the phone"
        ),
    ),
    NotificationKind(
        code="low_stock",
        label_uk="Матеріали закінчуються",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_WAREHOUSE,
        mutable=True,
        sent_by="stock_prediction.analyze_stock_and_predict",
        audience_note="whoever may book stock in, so whoever may order it",
    ),
    # ---- The machine. `backup_ok` is offered where MANAGE_SYSTEM is held and
    # nowhere else — never a foreman — which is what the plant already does and
    # what this row now pins. `job_failed` is the pair of it and cannot be
    # turned off: whoever hears «бекап успішний» has to be the one who notices
    # when it stops arriving, or the silence means nothing.
    NotificationKind(
        code="backup_ok",
        label_uk="Бекап бази вдався",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="backup_job._notify_backup_success",
        audience_note="MANAGE_SYSTEM holders, stealth included",
    ),
    NotificationKind(
        code="job_failed",
        label_uk="Збій фонової задачі",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=False,
        sent_by="scheduler_service._alert_admins_job_failed",
        audience_note="MANAGE_SYSTEM holders — «Директор» and «Програміст»",
    ),
    NotificationKind(
        code="component_down",
        label_uk="Частина системи не відповідає",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="heartbeat.report_component_changes",
        audience_note="MANAGE_SYSTEM holders, stealth included",
    ),
    NotificationKind(
        code="stealth_expiry",
        label_uk="Закінчився термін стелсу",
        importance=ROUTINE,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="stealth_expiry.expire_stealth",
        audience_note="MANAGE_SYSTEM holders, the hidden one included",
    ),
    # «ХК-1», 17.10.2026: the door's portal stopped taking the plant's changes --
    # the keys were refused, or people could not be synchronised. Once a day
    # each, deduplicated in Redis. Mutable: the card «Система → Hik-Connect»
    # says the same thing, so a director who reads the card daily may mute it.
    NotificationKind(
        code="hik_sync",
        label_uk="Hik-Connect: прохідна не синхронізована",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_SYSTEM,
        mutable=True,
        sent_by="hik_sync._alert_management",
        audience_note="MANAGE_SYSTEM holders, stealth included",
    ),
    # «Р-25», 03.10.2026: the server compressed (or refused) an export the
    # person uploaded and is waiting on. The answer to one's own act, so it is
    # the `post_deletion_decided` shape: never-mutable, to that person alone.
    # An uploader without a bot chat gets nothing here; the panel's pending
    # block is the channel then.
    NotificationKind(
        code="model_processed",
        label_uk="3D-модель оброблено",
        importance=IMPORTANT,
        offered_to=None,
        mutable=False,
        sent_by="model_worker._tell_the_uploader",
        audience_note="the person who uploaded, and nobody else",
    ),
    # «И-5b» (decision 7, 23.10.2026): a leaver's shared password not changed
    # or a key not taken back by its due time. Important and not mutable: the
    # message is the only thing between a closed checklist and an open
    # mailbox, and silence here reads exactly like «all closed».
    # «И-5c-fix» (24.10.2026): the same path carries the line every Workspace
    # rotation sends — the second pair of eyes on a password changed from the
    # site, so it is not mutable either.
    NotificationKind(
        code="offboarding_due",
        label_uk="Офбординг: прострочені кроки",
        importance=IMPORTANT,
        offered_to=Permission.MANAGE_ACCESSES,
        mutable=False,
        sent_by="offboarding.send_overdue_reminders,offboarding._tell_the_second_eyes",
        audience_note=(
            "each assignee of an overdue step (their own steps), and a summary to every "
            "MANAGE_ACCESSES holder; every MANAGE_ACCESSES holder on each Workspace "
            "password rotation"
        ),
    ),
)

KINDS_BY_CODE: dict[str, NotificationKind] = {k.code: k for k in NOTIFICATION_KINDS}


def kind(code: str) -> NotificationKind | None:
    """The catalogue entry, or None for a code this release does not know.

    None is an ordinary answer rather than an error: a person's `muted_kinds`
    may name a kind retired in a later release, and a row nobody can save is a
    worse outcome than a mute that no longer matches anything.
    """
    return KINDS_BY_CODE.get(code)


def is_eligible(
    entry: NotificationKind, permissions: set[Permission], rank: int | None = None
) -> bool:
    """Whether this person may be offered the switch at all.

    `offered_to=None` is eligible for everybody — those kinds are about the
    person themself and reach them whatever their bundle holds. A tuple is
    eligible on any one of its rights. `offered_from_rank` narrows a kind the
    emitter narrows; without a rank to compare the right alone answers.
    """
    if entry.offered_from_rank is not None and rank is not None and rank < entry.offered_from_rank:
        return False
    return entry.offered_to is None or any(right in permissions for right in audience(entry))


def audience(entry: NotificationKind) -> tuple[Permission, ...]:
    """The rights a kind is offered on, as a tuple whatever the row spelled.

    Empty for `offered_to=None`: that kind has no audience to derive, only the
    one person it is about.
    """
    if entry.offered_to is None:
        return ()
    if isinstance(entry.offered_to, tuple):
        return entry.offered_to
    return (entry.offered_to,)


def may_mute(entry: NotificationKind, rank: int) -> bool:
    """Whether somebody standing at this rank may switch this kind off.

    Two rules, in an order that matters: a never-mutable kind stays that way
    whatever rank reads it, and only then does the ladder answer. A rank can
    never unlock the security set, and no row but the announcement depends on
    who is asking at all.
    """
    if not entry.mutable:
        return False
    if entry.mutable_from_rank is None:
        return True
    return rank >= entry.mutable_from_rank
