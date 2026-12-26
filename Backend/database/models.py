import enum
import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from sqlalchemy.types import Numeric

from core.assistant_models import FAMILIES_SQL as ASSISTANT_FAMILIES_SQL
from core.assistant_models import LEVELS_SQL as ASSISTANT_LEVELS_SQL
from core.assistant_models import MODEL_ID_SQL as ASSISTANT_MODEL_ID_SQL
from core.assistant_models import PRESETS_SQL as ASSISTANT_PRESETS_SQL
from core.journal_policy import KEEP_FOREVER_SQL
from core.timeutils import now_kyiv
from database.config import Base

# --- On constraints ---
# Until migration `d3f1a70c9e42` this schema had two unique constraints, both of
# them incidental, and *no* CHECK constraints at all. Every rule the plant runs
# on -- one shift per foreman per day, one timesheet row per worker, stock is not
# negative, hours are hours -- lived only in Python, on one code path. Where two
# requests raced, or where anything wrote to this database that was not this
# application, the rule simply did not hold.
#
# Note that `default=` below is a *client-side* default: SQLAlchemy fills it in
# when the ORM builds the INSERT, and it does not exist in the database. That is
# why the columns that matter also carry `server_default`. A `psql` session, a
# migration or a future service omitting the column used to write NULL into
# columns the code then reads as numbers.
#
# The value CHECKs are deliberately CHECK constraints and not PostgreSQL ENUM
# types: a CHECK is one statement to change in 2031, an enum type is not.

# --- On indexes ---
# Until this point the database had no indexes beyond primary keys and a few
# unique columns. Every report, every opening of the foreman panel and every QR
# login turned into a sequential scan of tables that grow daily: print_logs gains
# a row per printed label, work_logs and attendances gain rows every shift.
#
#
# The composite indexes are shaped around specific hot queries rather than added
# just in case: their column order matches the order of the conditions in the WHERE.


class TaskType(str, enum.Enum):
    SOLDERING = "Паяння"
    WELDING = "Зварювання"
    ASSEMBLY = "Збірка"


# --- 2. DATA MODELS ---
class Worker(Base):
    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    full_name: Mapped[str] = mapped_column(String, nullable=False)
    unique_code: Mapped[str | None] = mapped_column(String, unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    email: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    tg_chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # The phone whose cabinet link bound this chat («СК-35»). NULL for a chat bound
    # from a password, and for one bound before the column. It stays filled when the
    # chat goes with that phone: an empty chat beside a filled column is how the
    # cabinet knows to say so (`self_profile.own_profile`); every other clear
    # empties both. `use_alter` because `worker_devices` points back here.
    tg_bound_device_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "worker_devices.id",
            ondelete="SET NULL",
            name="fk_workers_tg_bound_device_id",
            use_alter=True,
        ),
        nullable=True,
    )

    # Legacy PIN (unsalted SHA-256). Kept only for a smooth transition: on the first
    # successful login the value moves to password_hash (bcrypt) and is cleared here.
    # No new rows are written to it.
    pin_code: Mapped[str | None] = mapped_column(String, nullable=True)

    # Management password -- bcrypt. Empty for ordinary workers:
    # they only ever sign in through the tablet's QR code.
    password_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    # When the password above was chosen («СК-52», P-187.2): stamped by
    # `core.passwords.store_password`, cleared by `drop_password`, read by the
    # card as «Пароль: задано {date}». NULL beside a hash is a password older
    # than the column, read «Пароль: є»; a date without a hash is refused
    # (ck_workers_password_stamp_needs_password). The legacy rehash leaves it.
    password_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Set by the temporary passwords the plant issued until 28.08.2026, cleared
    # by change_own_pin. Such a password was meant to survive exactly one login:
    # it was spoken aloud across a shop floor, and until it was replaced two
    # people knew it. Nothing sets this any more — the column stays because the
    # passwords issued before then are still in use, and their holders must
    # still meet the gate. Same NOT NULL + server_default shape as is_hidden —
    # a nullable boolean here would resurrect the NULL-rows bug documented below.
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Whether this account's missing password is a reset rather than a
    # promotion. Both states look identical in the columns — no hash, no pin —
    # and they need two different sentences on the login screen, one opening
    # «Вас підвищено» and one opening «Ваш пароль скинуло керівництво».
    # Telling them apart is the whole reason this is a column and not a
    # `password_hash IS NULL` check.
    password_reset_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Until when this account may invent its own first password. NULL means the
    # window is SHUT, which is what almost every row holds almost always — and
    # what a row must fall back to if anything ever fails to stamp it.
    #
    # It exists because the two columns above describe a state with no clock on
    # it. «No hash, no pin, and a management bundle» was the whole of what
    # /auth/set-first-password asked, so an account promoted in March could
    # still have its password set by whoever knew its phone number in
    # September. The four events that create that state — a bundle change, a
    # post change onto a password bundle, registration straight onto one, a
    # reset — now each stamp an hour, and the hour is the only time the door
    # answers. Nullable rather than NOT NULL with a default in the past:
    # «вікна немає» is honestly an absence, and those four writers are the only
    # ones there will ever be.
    first_password_open_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # «Вхід без QR-коду» («СК-48», P-179), retired by «СК-54» (P-187.4,
    # 11.12.2026): one road to a password for every account made the switch
    # pointless. The column stays, unread and unwritten, so no migration ran;
    # `tests/test_first_password_road.py` refuses a reader outside this file,
    # the migrations and `worker_merge.CARD_FATES`.
    entry_without_qr: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # The table PIN (batch «З», «З-5b», 11.09.2026): 4-6 digits typed at a
    # station beside the payroll number, so a person can take a table without
    # a phone. A bcrypt hash through core/passwords.py, like password_hash, and
    # deliberately a credential of its own: it is short and typed where a
    # colleague can watch, so it must never be the thing that guards a
    # management login. Both or neither (ck_workers_station_pin_pair): a date
    # without a hash claims a PIN nobody can use. services/station_pin.py.
    station_pin_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    station_pin_set_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # «Вхід з дому» («СК-45», P-125 D2): a password of its own for the read-only
    # door from home, never `password_hash` -- that column means «a management
    # account with a password» to the promotion, the bot and both change routes.
    # bcrypt through core/passwords.py. `home_password_chat_id` is the chat that
    # was bound when the password was set: the door is open only while
    # `tg_chat_id` still equals it (core/home_session.home_door_open), so any
    # change of chat ends the password with no hook in the seven paths that
    # empty a chat. All three or none (ck_workers_home_password_whole).
    home_password_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    home_password_set_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    home_password_chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # When `tg_chat_id` last became a chat (both bind sites stamp it). The same
    # chat id can come back after a clear -- a private chat's id is the
    # person's own -- so equality alone would revive every older home session;
    # the door also needs `home_password_set_at >= tg_bound_at`. NULL: bound
    # before the column existed.
    tg_bound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # NOT NULL with a server default. A NULL here reaches the permission lookup
    # as an empty list, so the account is silently locked out of everything and
    # the reason is invisible.
    #
    # Still a string code, not an id: fourteen places compare it to a literal
    # («'super_admin'», «.in_([...])»), and an FK to roles.code buys referential
    # integrity without touching a single one of them.
    system_role: Mapped[str] = mapped_column(
        String,
        ForeignKey("roles.code", name="fk_workers_system_role", ondelete="RESTRICT"),
        default="worker",
        server_default="worker",
        nullable=False,
    )
    specialization: Mapped[str | None] = mapped_column(String, nullable=True)

    # Historic, as of 26.08.2026: nothing writes these and nothing reads them.
    # They were edited on three screens and priced into no calculation at all
    # (audit M-6) — payroll works from the two rates typed into its own modal
    # and the post's «Висока ставка» flag. The columns keep what was typed into
    # them, because a figure a director entered deliberately is not this
    # change's to delete; the screens that invited it are gone.
    hourly_rate: Mapped[int | None] = mapped_column(Integer, default=0)
    rate_solder: Mapped[int | None] = mapped_column(Integer, default=0)
    rate_weld: Mapped[int | None] = mapped_column(Integer, default=0)
    rate_assemble: Mapped[int | None] = mapped_column(Integer, default=0)

    # NOT NULL + server_default: older rows used to hold NULL here, and the condition
    # `is_hidden == False` yields NULL rather than TRUE in SQL -- which is how workers
    # silently vanished from lists (the director's panel came up empty).
    is_hidden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Stealth level 1: hidden ONLY from the director's «Статуси бригадирів»
    # board. is_hidden above is level 3 -- hidden everywhere (rosters, TV,
    # broadcasts) and therefore unmarkable. Two flags rather than an enum so
    # every existing `.isnot(True)` read keeps working untouched.
    #
    # The NUMBERS were swapped in batch 10 (owner's instruction): they now climb
    # with how much is hidden. No column moved -- a level is a name for a
    # combination of these flags and lives only in the labels.
    is_hidden_from_status: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Stealth level 2 = is_hidden PLUS this flag: hidden everywhere level 3
    # hides, except the «Статуси бригадирів» board, where the person stays
    # visible. A flag on top of is_hidden rather than an enum so every existing
    # `.isnot(True)` read keeps hiding them untouched; the status board is the
    # single carve-out reader.
    show_in_status_when_hidden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # «Може відмічати себе». Off for everybody by default, which is the rule
    # the plant already runs on: a foreman is kept out of his own roster
    # because his presence is written when he submits the shift, and anybody
    # else's deliberate mark outranks that (core/timesheet.py).
    #
    # The owner, 22.08.2026: «самого себя показывать нет смысла».
    # And the exception, same message: «может ли он себя отмечать или нет».
    #
    # NOT NULL with a server default, like every boolean above it: a NULL here
    # would read as neither true nor false in `.is_(True)` and quietly decide
    # somebody's visibility with nothing on screen to explain it.
    can_mark_self: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # «Поза рейтингом» — once an independent axis, never a stealth level: it
    # kept a person off the shop-floor TV board and nothing else. The board and
    # its route went with the TV («M2-31», 11.11.2026), and with them the switch
    # in the dossier and the field in the API: no code reads or writes this
    # column any more. It stays so that nothing anybody set is deleted, and so
    # that a future rating — which would read through a device session, never a
    # sessionless route — has the marks waiting for it.
    is_hidden_from_rating: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Stealth with an end date. NULL means indefinite — which is what every
    # stealth set before batch 10 is, so no backfill can invent a deadline. The
    # 03:00 job is the ONLY writer that acts on it: the day after this date it
    # clears the flags and NULLs the column, and every reader stays the plain
    # `.isnot(True)` flag read it already was.
    stealth_until: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Why, who, when. The reason is optional -- see the note where
    # ck_workers_stealth_reason used to be, below -- but the author and the
    # timestamp are stamped on every stealth change regardless, so a name that
    # quietly stopped appearing always has somebody's name against it.
    stealth_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Self-reference, SET NULL: deleting the director who set the stealth must
    # not take the hidden worker with them, and must not block the deletion
    # either. The card resolves the name from the roster it already has.
    stealth_set_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    stealth_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Historic, as of the D1 migration: the per-person Control Panel override
    # became an ordinary row in granted_permissions below, and nothing reads
    # this column any more. It stays one release as the cheap rollback — the
    # downgrade writes it back from the array.
    is_elite: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Per-person deviations from the bundle: effective rights are
    # bundle ∪ granted − revoked, computed in core/security.permissions_for
    # and nowhere else. Arrays rather than a child table, deliberately:
    # `permissions_for` is synchronous with six sessionless callers, and only
    # columns of the Worker row itself arrive there for free on the bare
    # `select(Worker)` in get_current_user. Codes are Permission values;
    # an unknown one (a right removed from the code) is skipped with a
    # warning, the same rule the registry applies to role_permissions rows.
    granted_permissions: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, server_default="{}", nullable=False
    )
    revoked_permissions: Mapped[list[str]] = mapped_column(
        ARRAY(String), default=list, server_default="{}", nullable=False
    )
    # Session revocation counter: the JWT carries {"ver": token_version} and
    # get_current_user rejects a mismatch. Bumped on role change, so demoting
    # a director kills their live cookie instead of waiting out the 12 h TTL.
    # Legacy tokens without "ver" read as 0 — valid until the first bump.
    token_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    # «Вашу роль змінено: X → Y», waiting to be shown. The role the person wore
    # BEFORE the change; `system_role` above is the Y, so one column carries the
    # whole sentence. NULL is the normal state and means there is nothing to
    # tell them — the pair is stamped by update_worker_role and cleared
    # together when the person acknowledges the notice.
    #
    # Why a column at all: the change kills their cookie, so there is no live
    # session left to show a toast in. Whatever they are told has to survive
    # until they next sign in, and AdminActionLog is free text written for a
    # director to read, not a per-person queue.
    role_notice_from: Mapped[str | None] = mapped_column(String, nullable=True)
    role_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # The day this person starts. NULL means «вже працює» -- which is what
    # every row written before this column existed is, so there is no backfill
    # to invent. The owner, 21.08.2026: «выбрать дату когда человек войдёт».
    #
    # Read by get_allowed_workers, and therefore by assert_worker_on_roster:
    # somebody who has not started yet cannot be marked present, not by a
    # button and not by a forged worker_id either. HR sees them in «Штат» from
    # the moment they are entered -- that is the whole point of entering them
    # early -- with the date on the card.
    #
    # A Date, not a timestamp: nobody starts at 14:30, and a timestamptz would
    # drag the «which day is it» question into a column that is only ever
    # compared against today_kyiv().
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    # «Офіційно» or «неофіційно» -- whether the plant carries this person on
    # the books. NULL is «не вказано», and it is the state most of the roster
    # is in on the day this ships: there is no way to work it out from anything
    # already stored, so inventing an answer would be inventing a fact about
    # somebody's employment. HR fills them in from «До заповнення».
    #
    # Office-side only. It is not in any payload the tablet receives: a foreman
    # marking attendance has no business knowing how his crew is employed, and
    # the fastest way to leak it would be to add it to a roster row «for
    # completeness».
    employment_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # The first working day, as a fact rather than a plan -- `starts_on` above
    # is the plan, and it is cleared the moment it arrives. Backfilled by
    # a3d7f1c9e582 from the earliest shift the person was marked present on,
    # which is the only evidence the database holds; whoever has never been
    # marked comes out NULL and lands in «До заповнення».
    #
    # Static. Nothing recomputes it, because somebody who left and came back
    # has one date the office cares about and it is the first one.
    employed_since: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Since when the current `employment_kind` holds. Stamped beside every
    # write of that column and cleared with it; NULL means the office never
    # said. NOT backfilled by a6e3d9c2b571 — there was no evidence to read a
    # date from, and a stamp invented by a migration would claim the whole
    # roster changed its paperwork on deploy night.
    employment_kind_since: Mapped[date | None] = mapped_column(Date, nullable=True)

    # The trial period, as two dates on the person rather than a question in
    # `trainee_promotions`: when they were put onto the trainee post, and when
    # they stopped wearing it — promoted from a tablet, moved from the dossier,
    # or simply taken off it. `services/trainee_promotions.note_post_change`
    # is the one writer of both going forward; a6e3d9c2b571 backfilled history
    # from qualifying attendance days and resolved promotions, evidence only.
    # An open internship is started IS NOT NULL AND ended IS NULL; the CHECK
    # below keeps the pair from ever reading backwards.
    internship_started_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    internship_ended_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    # «Этот номер 101 по-прежнему закрепляется за этим человеком» (owner,
    # 20.08.2026). NULL means the person works here; a timestamp means they do
    # not, and the row stays so `unique_code` stays theirs — the unique index
    # on that column is what reserves the number, at no extra cost.
    #
    # Deliberately NOT is_hidden. Stealth is a director's decision about
    # visibility with a 03:00 job that lifts it; this is a fact about
    # employment. Sharing a column would mean restoring somebody from the
    # archive could reveal a person who was hidden on purpose.
    #
    # Rosters filter on it. Reports and payroll do NOT: a person who left in
    # March is still owed for the shifts they worked in March (invariant 3).
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Self-reference, SET NULL: deleting the director who archived somebody
    # must not take the archived worker with them, and must not block the
    # deletion either. Same shape as stealth_set_by_id above.
    archived_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    # Why they are in the archive: 'dismissed' or 'internship_failed' («К-N16»,
    # owner 11.09.2026). The reason is what is STORED and the status is
    # DERIVED from it — `core/worker_status.py` and `lib/workerStatus.ts` read
    # the same rule off this pair — so no screen invents a third word and no
    # writer has to keep two columns agreeing. NULL on everybody who works
    # here, and on everybody archived before this column existed: the plant
    # knows they left and not why, which is the truth rather than a guess.
    # Two CHECKs, both with a sentence in CONSTRAINT_MESSAGES (d8f1a3c5e580).
    archive_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)

    __table_args__ = (
        # Worker lists are filtered by role together with is_hidden everywhere
        # (get_allowed_workers, the director's panel, management broadcasts).
        Index("ix_workers_role_hidden", "system_role", "is_hidden"),
        Index("ix_workers_spec_hidden", "specialization", "is_hidden"),
        # Finding Telegram notification recipients.
        Index("ix_workers_tg_chat_id", "tg_chat_id"),
        # Every roster reads `archived_at IS NULL`, which is most of the table.
        # The archive list reads the other side, and that one is small.
        Index("ix_workers_archived_at", "archived_at"),
        # The reason is one of two, and it belongs only to somebody who is
        # actually archived. In the schema (invariant 9) because two writers
        # stamp it — the dossier's archive button and a trial period resolved
        # as failed on a tablet — and a reason left behind on a person who came
        # back would put «Звільнений» on the roster beside somebody at work.
        # Messages in CONSTRAINT_MESSAGES.
        #
        # «Ш-6» (f3a8c6d2e914) added the third code, `duplicate` — a card typed
        # twice, archived rather than deleted («Ш-3»). Until then a duplicate
        # was stored as NULL and only its journal line said why.
        CheckConstraint(
            "archive_reason IS NULL OR archive_reason IN "
            "('dismissed', 'internship_failed', 'duplicate')",
            name="ck_workers_archive_reason",
        ),
        CheckConstraint(
            "archive_reason IS NULL OR archived_at IS NOT NULL",
            name="ck_workers_archive_reason_archived",
        ),
        # Three values and NULL, and the schema says so rather than the service
        # (invariant 9): this column is written from three places -- the
        # registration form, the dossier and «До заповнення» -- and a typo in
        # any of them would otherwise tint the calendar by a string nobody
        # recognises. Message in CONSTRAINT_MESSAGES. 'trainee' is the PAPER
        # status (D2), independent of the trainee posts in `specializations`.
        CheckConstraint(
            "employment_kind IS NULL OR employment_kind IN ('official', 'unofficial', 'trainee')",
            name="ck_workers_employment_kind",
        ),
        # An internship cannot end before it starts. In the schema (invariant
        # 9) because two writers stamp the pair — the dossier save and the
        # promotion resolve — and they must not be able to disagree into
        # nonsense. Either half alone is fine: history often knows one date
        # and not the other. Message in CONSTRAINT_MESSAGES.
        CheckConstraint(
            "internship_started_on IS NULL OR internship_ended_on IS NULL "
            "OR internship_ended_on >= internship_started_on",
            name="ck_workers_internship_dates",
        ),
        # A right cannot be granted and revoked at once — the pair would read
        # differently in permissions_for (revoked wins) and on the screen
        # (both boxes ticked), and only one writer exists, so overlap is a bug
        # in that writer. The schema says so (invariant 9); message in
        # CONSTRAINT_MESSAGES.
        CheckConstraint(
            "NOT (granted_permissions && revoked_permissions)",
            name="ck_workers_permission_overlap",
        ),
        # The table PIN and its date travel together (e7b3c9d5a216). Message in
        # CONSTRAINT_MESSAGES.
        CheckConstraint(
            "(station_pin_hash IS NULL) = (station_pin_set_at IS NULL)",
            name="ck_workers_station_pin_pair",
        ),
        # The home password, its date and its chat travel together («СК-45»,
        # the migration of that name). Message in CONSTRAINT_MESSAGES.
        CheckConstraint(
            "(home_password_hash IS NULL) = (home_password_set_at IS NULL) "
            "AND (home_password_hash IS NULL) = (home_password_chat_id IS NULL)",
            name="ck_workers_home_password_whole",
        ),
        # A password's date stands only beside a password («СК-52»). Message in
        # CONSTRAINT_MESSAGES.
        CheckConstraint(
            "password_set_at IS NULL OR password_hash IS NOT NULL",
            name="ck_workers_password_stamp_needs_password",
        ),
        # This used to be a CHECK naming the seven roles. Roles became data in
        # batch 10, so the closed set moved into `roles` and the guarantee is
        # now fk_workers_system_role (declared on the column above). It is
        # RESTRICT for the same reason the CHECK existed: a value nothing knows
        # about grants nothing while still looking like a role, and deleting a
        # bundle out from under its wearers is exactly how that happens.
        # ck_workers_stealth_reason used to stand here, forcing a reason on
        # every hidden row. Dropped in a4e7c2b9f513 by the owner's decision:
        # hiding somebody is urgent often enough that a mandatory field only
        # delays it, and AdminActionLog records who hid whom and when whether a
        # reason was typed or not. The column stays nullable and every reader
        # already treats NULL as "no reason given".
    )


class WorkerPhoto(Base):
    """One person's face, in the two sizes every screen asks for.

    A table of its own rather than two columns on `workers`, and the reason is
    the roster: `select(Worker)` runs every two minutes on every management
    screen and on every foreman tablet, and a blob column would be dragged
    across the wire each time by every one of those queries. Nothing here is
    read unless a browser asks for the image itself.

    In Postgres rather than on a disk, which is the other half of the same
    decision. The only writable mount the backend has is `./Backend/logs`;
    the database has a nightly encrypted backup whose restore is verified in
    CI (docs/backups.md). A hundred people at ~44 KB each is a few megabytes —
    the plant will not notice it, and a photo that survives a rebuild of the
    machine is worth more than the bytes.

    `version` is what makes the URL cacheable. The image is served with a long
    `Cache-Control`, so a replacement would otherwise stay invisible behind a
    browser cache; every reader ships `?v=` from this counter, and a new photo
    bumps it, which is a new URL. It is also why the roster carries
    `photo_version` and nothing else about the picture.

    `bg_removed` records what actually happened rather than what was asked
    for: the cut-out is decoration, a photo the model could not read is stored
    as it came in (owner decision, 25.08.2026), and this column is the only way
    to tell the two apart afterwards.
    """

    __tablename__ = "worker_photos"

    # The worker id IS the key: one person, one photo. A surrogate id would
    # allow two rows for one person and leave "which is current" to be decided
    # by whoever reads them.
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", ondelete="CASCADE", name="fk_worker_photos_worker_id"),
        primary_key=True,
    )
    # 480px, what a dossier or a card shows.
    full: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # 96px, what an attendance row shows — a hundred of them on one screen, so
    # the size the tablet downloads matters more than the detail it keeps.
    thumb: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # The frame both squares were cut out of: upright, background already
    # replaced, capped at the segmentation model's own 1600px. Re-cropping
    # needs pixels outside the kept square, and this is the only place they
    # survive. NULL on every photograph stored before 27.08.2026 — those can
    # be replaced but not re-cropped.
    original: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # The window taken from `original`, in its own pixel coordinates, so the
    # crop editor opens where the last one left off. NULL means «wherever the
    # automatic crop decided» — the editor then starts from that same guess.
    crop_x: Mapped[int | None] = mapped_column(Integer, nullable=True)
    crop_y: Mapped[int | None] = mapped_column(Integer, nullable=True)
    crop_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    bg_removed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Role(Base):
    """A named permission bundle («набір прав») — see core/role_registry.py.

    `code` is the exact string stored in workers.system_role, which is why it
    carries the unique constraint the FK points at. The seven builtin rows are
    seeded by migration `f2a6c9b4d817` from BUILTIN_ROLES and marked
    `is_builtin`; the director creates the rest from «Системні ролі».

    Three flags are behaviour, not decoration, and each one is read somewhere
    that has nothing to do with permissions:

    - `is_management` — no «авто-явка» row, off the foreman's worker list, out
      of the line broadcasts.
    - `long_session` — signs in with a password + Telegram instead of a QR
      scan, must have a Telegram account, and works off the factory LAN.
    - `rank` — who may edit whom, and who hears about shift paperwork.
    """

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label_uk: Mapped[str] = mapped_column(String(60), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, server_default="999", nullable=False)
    # Builtin bundles may be re-permissioned but never renamed away or deleted:
    # the code compares against these literals in fourteen places, and
    # `super_admin` is the break-glass account.
    is_builtin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    is_management: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    long_session: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # A post's own bundle («базові права посади», code `post_{spec.id}`),
    # created and repointed only by the post machinery in
    # services/admin_rights.py. Hidden from «Системні ролі» and refused by the
    # direct roles CRUD: the screen that edits it is the post's own
    # «Права посади», and letting both edit the same row would put one change
    # under two names in the journal.
    is_post_base: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # Which sections of «Панель керування» this bundle opens («Р-16»,
    # 24.09.2026). NULL is the rule that held before this column existed:
    # every section the bundle's own rights already allow. A list narrows that
    # further and can never widen it -- the per-section permission stays the
    # floor, and an id the nav does not recognise is simply skipped. The ids
    # are the client's (`features/control-panel/nav.ts`), which is why there is
    # no CHECK over them: a section renamed in a deploy would otherwise turn
    # into a failed migration.
    control_panel_sections: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)

    # Worn by somebody who is not staff («У-1», 02.10.2026): the partner in
    # Dnipro who places the orders. Not on any roster, not on the TV, not in
    # the day's «Працівники» sheet, and given, edited or taken away only by a
    # holder of ASSIGN_EXTERNAL_POSTS (the programmer). A flag of its own and
    # not a rank: rank 5 would pull the partner into shift alerts he cannot
    # mute, and the ladder says who manages whom -- he manages nobody.
    is_external: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_roles_code"),
        # The ladder is comparative and small; a rank outside it is a typo that
        # would silently put a storekeeper above the director.
        CheckConstraint("rank >= 0 AND rank <= 6", name="ck_roles_rank"),
        # The builtins are the plant's own people; an external builtin would
        # take every one of its wearers off every floor list at once.
        CheckConstraint("NOT (is_builtin AND is_external)", name="ck_roles_external_not_builtin"),
    )


class RolePermission(Base):
    """One right held by one bundle.

    A join table rather than an array column: the rights matrix in the panel
    ticks and unticks single cells, and `permission_code` is validated against
    the Permission enum on the way in — an unknown code here is skipped with a
    warning when the registry loads, never granted.
    """

    __tablename__ = "role_permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    role_code: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("roles.code", name="fk_role_permissions_role_code", ondelete="CASCADE"),
        nullable=False,
    )
    permission_code: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        # The panel sends the whole row of the matrix on every save, so a
        # double-click used to be able to insert the same right twice.
        UniqueConstraint("role_code", "permission_code", name="uq_role_permissions_role_perm"),
    )


class Specialization(Base):
    """The dictionary of assignable posts (owner decision D-5).

    `code` is the exact string stored in workers.specialization. Seeded rows
    carry the historic English codes (translated via ROLE_TRANSLATIONS at the
    edge); director-created rows carry the Ukrainian name itself — every
    report already displays an unknown code as-is, so no reader changes.

    Retirement blocks NEW assignment only: workers holding a retired code
    keep it, and every reader keeps displaying it.
    """

    __tablename__ = "specializations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # English slug only, enforced by ck_specializations_code_slug (owner rule
    # 03.09.2026: the database stores no Cyrillic codes). What a person reads
    # lives in label_uk; f3b8d2c6a917 split the two apart.
    code: Mapped[str] = mapped_column(String, nullable=False)
    # The Ukrainian name every screen shows. For director-created posts this
    # holds exactly what was typed; the slug in `code` is derived from it.
    label_uk: Mapped[str] = mapped_column(String, nullable=False)
    is_retired: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # The director's drag-order for «Довідник посад» — the ONE ordering every
    # roster and report sort derives from (services/spec_order.py). Positions
    # are rewritten 1..N on each reorder; create_specialization appends max+1.
    # 9999 = "end of the list", relied on only by raw SQL inserts.
    display_order: Mapped[int] = mapped_column(Integer, server_default="9999", nullable=False)
    # The rate this post is paid at («Щ», 16.10.2026), one row of `pay_rates`.
    # The link is live: moving a post to another rate reprices its unpaid days,
    # and a paid day keeps the amount frozen on its receipt line. A row written
    # without one is born on the plant's default rate -- a SQL default, so a
    # test fixture or a script that knows nothing about rates still lands on a
    # valid post (`services/pay_rates.py` names the rate explicitly).
    pay_rate_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pay_rates.id", name="fk_specializations_pay_rate_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=sa_text("(SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1)"),
    )
    # The permission bundle a person gets when they are registered onto this
    # post — the one field that joins «що людина робить» to «що вона може».
    # NOT NULL with 'worker' as the floor: a post whose rights are unspecified
    # would have to be resolved by guessing, and the guess would be a security
    # decision. Deliberately a DEFAULT and not a lock — the dossier can still
    # give one solderer the foreman's bundle without inventing a post for him.
    default_role_code: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("roles.code", name="fk_specializations_default_role_code", ondelete="RESTRICT"),
        server_default="worker",
        nullable=False,
    )

    # Whether this post is a trial period rather than a job. A flag and not a
    # prefix match on the label: two of the three trainee posts were typed in
    # by hand as Ukrainian codes and the third is seeded English, so there is
    # no spelling to match on — and «Студент» would match most guesses at one.
    is_trainee: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    # What a trial period on this post ends in. One code is automatic, several
    # are what the foreman chooses between, NULL is «ask, and offer everything
    # ordinary». See core/trainee_policy.py — the shape of this column IS the
    # choice logic. No foreign key: PostgreSQL has none for array elements, so
    # the service filters what it finds here against the live dictionary.
    trainee_next_posts: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)

    # How many marked days a trial on this post lasts («Э-1», 17.10.2026) --
    # read only where `is_trainee` is set. Until a4c7e2f9b318 this was the
    # constant five for every trainee post. A changed number applies to
    # everybody on the post from the next nightly pass: the count is derived
    # from attendance, nothing about it is stored on the person.
    trainee_days: Mapped[int] = mapped_column(
        Integer, default=5, server_default="5", nullable=False
    )

    # Which trade a post belongs to («Р-20», 24.09.2026). The trainee picker
    # asks for the group first and the post second, so the group is what makes
    # a list of twenty posts answerable on a tablet. NULL means «nobody has
    # said yet» and is the honest state for most of the dictionary: the
    # migration filled in only what the repository already knew -- the two
    # trades from core/print_roles.py and the fixed head of management -- and
    # left the rest for the head of HR to name on the post card.
    group_code: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # The post the picker falls back to when somebody chooses a group and no
    # post inside it. One per group, and only on a post that has a group:
    # both halves are constraints below rather than service rules, because the
    # picker reads this column with no second opinion to fall back on.
    is_group_default: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    __table_args__ = (
        # Named so the central IntegrityError handler can translate a race
        # between two directors adding the same post (invariant 9).
        UniqueConstraint("code", name="uq_specializations_code"),
        # The owner's English-only rule as schema: no reader has to wonder
        # which alphabet a stored code is in. Labels are free Ukrainian.
        CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_specializations_code_slug"),
        # «Р-20»: the five groups, spelled out here and in the migration that
        # created them. A sixth would be a code change and a deploy -- which is
        # the point: a group is read by the trainee picker and by the roster
        # order, and both would have to learn it.
        CheckConstraint(
            "group_code IS NULL OR group_code IN "
            "('solderer', 'welder', 'handyman', 'feeder', 'management', 'office')",
            name="ck_specializations_group",
        ),
        CheckConstraint(
            "NOT is_group_default OR group_code IS NOT NULL",
            name="ck_specializations_group_default_in_a_group",
        ),
        CheckConstraint(
            "trainee_days BETWEEN 1 AND 60",
            name="ck_specializations_trainee_days",
        ),
        Index(
            "uq_specializations_group_default",
            "group_code",
            unique=True,
            postgresql_where=sa_text("is_group_default"),
        ),
    )


class PostDeletionRequest(Base):
    """«Запросити видалення» from somebody who may not retire a post («Р-16»).

    A post is never deleted -- «Вивести з ужитку» retires it, keeps everybody
    wearing it (D-5) and «Повернути» undoes it -- and since 25.09.2026 only
    rank 5 and above retire one directly. Below that, the group leader and the
    HR manager ask with one line of reason; the people who decide are told, one
    of them accepts (the post is retired in the same transaction) or declines
    with a line of their own, and the asker is told the answer.

    The post is named by a text copy rather than a foreign key: the copy is
    what the request said when it was made, and it survives a later rename.

    One open request per post, by a partial unique index: two people asking the
    same thing is one question, and the second asker is told so.
    """

    __tablename__ = "post_deletion_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    spec_code: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_label: Mapped[str] = mapped_column(String(120), nullable=False)
    requested_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_post_deletion_requests_worker", ondelete="SET NULL"),
        nullable=True,
    )
    requested_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), server_default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="open", nullable=False)
    decided_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The decider's one line. Required on a decline -- «відхилено» without the
    # why is the answer the asker cannot act on -- optional on an accept.
    decision_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'accepted', 'declined')",
            name="ck_post_deletion_requests_status",
        ),
        Index("ix_post_deletion_requests_created_at", "created_at"),
        Index(
            "uq_post_deletion_requests_open",
            "spec_code",
            unique=True,
            postgresql_where=sa_text("status = 'open'"),
        ),
    )


class DefectReason(Base):
    """The dictionary of scrap reasons, built exactly like Specialization (D-5).

    Defects used to be one boolean and nothing else: the plant could say how
    much was scrapped and never why. A code list would have meant a deploy
    every time the shop found a new way to ruin a battery, so the list is data
    the director edits — same table shape, same retirement rule.

    `code` is the Ukrainian text itself, as with posts: every reader prints it
    as-is, so a director-added reason needs no translation table anywhere.

    Retirement hides a reason from NEW records only. Rows already carrying it
    keep it, and every report keeps showing it — a quality history that
    rewrites itself when a dropdown changes is worse than no history.
    """

    __tablename__ = "defect_reasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    is_retired: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    display_order: Mapped[int] = mapped_column(Integer, server_default="9999", nullable=False)

    __table_args__ = (UniqueConstraint("code", name="uq_defect_reasons_code"),)


class ProductionOrder(Base):
    """One order from the customer -- in practice the partner in Dnipro («У-2»).

    Placed by a holder of MANAGE_ORDERS, corrected by him while it is placed
    (each correction a `ProductionOrderRevision`), shipped or closed by the
    plant (APPROVE_ORDERS). «Done» is never stored: how much of an order is
    made and through «ВТК» is read from `battery_units.order_id`, so the bar on
    the screen is the scan log and nothing else.

    `order_number` is `ORD-{id:05d}`, set by the service right after the
    insert; `external_number` is the customer's own. `stock_status` and
    `stock_report` are the warehouse's answer on the day the order was placed
    (`ok`, `short`, `unknown` -- the page re-reads it live), and
    `shortage_note` / `shortage_eta` the placer's «довеземо до». `description`
    is the three-column stub's own field from before «У»; nothing writes it.
    """

    __tablename__ = "production_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    order_number: Mapped[str | None] = mapped_column(String, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12), default="placed", server_default="placed", nullable=False
    )
    external_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    customer: Mapped[str] = mapped_column(String(120), server_default="", nullable=False)
    placed_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_production_orders_placed_by", ondelete="SET NULL"),
        nullable=True,
    )
    placed_by_name: Mapped[str] = mapped_column(String(120), server_default="", nullable=False)
    placed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(1000), server_default="", nullable=False)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shipped_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # «ЗВ-9» (P-211): why it was cancelled, off a short list; NULL is an order
    # cancelled before the list existed, whose `cancel_reason` says it all.
    cancel_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # «ЗВ-9»: closed by hand with something still owed. The status is
    # `shipped`, the quantities stay as ordered, and the reason says why.
    closed_short: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )
    close_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # «ЗВ-9»: put away from the closed lists; only a shipped or a cancelled order.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_production_orders_archived_by", ondelete="SET NULL"),
        nullable=True,
    )
    archived_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    stock_status: Mapped[str] = mapped_column(String(8), server_default="unknown", nullable=False)
    stock_report: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    shortage_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    shortage_eta: Mapped[date | None] = mapped_column(Date, nullable=True)
    # «ЗВ-0a»: the last scanned stage at the moment of the shipment, so the
    # order keeps reading whole after the plant's route moves. NULL is an
    # order shipped before the setting existed and reads as `ready`.
    shipped_stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    # «У-9b» (P-167 D7): the token the form mints when it opens. A second
    # POST of the same token returns the first order instead of placing a
    # second one -- a lost answer over the internet is not a second order.
    # NULL for every order placed without one (all of them before «У-9b»).
    client_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # «ЗВ-5» (P-183): «Етапи зі сканером» belong to the order, not the plant.
    # A table scanning a pack of this order requires the highest ticked stage
    # below its own, and the order is ready past the last ticked one
    # (`core.route`, read through `services.order_route`). A new order gets
    # the four work stages; «Пакування» stays off. At least one, by CHECK.
    scan_assembly: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    scan_welding: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    scan_soldering: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    scan_testing: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    scan_packing: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )

    items: Mapped[list["ProductionOrderItem"]] = relationship(
        "ProductionOrderItem",
        order_by="ProductionOrderItem.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('placed', 'shipped', 'cancelled')", name="ck_production_orders_status"
        ),
        CheckConstraint(
            "stock_status IN ('ok', 'short', 'unknown')", name="ck_production_orders_stock_status"
        ),
        CheckConstraint(
            "(status = 'shipped') = (shipped_at IS NOT NULL)",
            name="ck_production_orders_shipped_fields",
        ),
        CheckConstraint(
            "(status = 'cancelled') = (cancelled_at IS NOT NULL)",
            name="ck_production_orders_cancelled_fields",
        ),
        # «ЗВ-3»: `packed` once packing is the last ticked stage.
        CheckConstraint(
            "shipped_stage IS NULL OR shipped_stage IN "
            "('assembled', 'welded', 'soldered', 'ready', 'packed')",
            name="ck_production_orders_shipped_stage",
        ),
        CheckConstraint(
            "scan_assembly OR scan_welding OR scan_soldering OR scan_testing OR scan_packing",
            name="ck_production_orders_route_not_empty",
        ),
        UniqueConstraint("client_token", name="uq_production_orders_client_token"),
        # «ЗВ-9»: a close by hand is a shipped order with its reason, and only that.
        CheckConstraint(
            "(NOT closed_short AND close_reason IS NULL) OR "
            "(closed_short AND status = 'shipped' AND close_reason IS NOT NULL "
            "AND char_length(btrim(close_reason)) >= 1)",
            name="ck_production_orders_closed_short",
        ),
        CheckConstraint(
            "cancel_kind IS NULL OR (status = 'cancelled' "
            "AND cancel_kind IN ('mistake', 'customer', 'replaced', 'other'))",
            name="ck_production_orders_cancel_kind",
        ),
        CheckConstraint(
            "archived_at IS NULL OR status IN ('shipped', 'cancelled')",
            name="ck_production_orders_archived",
        ),
    )


class ProductionOrderDraft(Base):
    """An order somebody began and did not place («ЗВ-8», P-211).

    Scratch, not the plant's record: the form's fields as typed (`payload`, the
    frontend's `DraftFields`), seen by its author alone and really deleted.
    `token` is the one-press token the form minted (`production_orders.
    client_token`), so the placement finds the draft it came from and takes it
    away in the same transaction.
    """

    __tablename__ = "production_order_drafts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_production_order_drafts_owner", ondelete="CASCADE"),
        nullable=False,
    )
    token: Mapped[str] = mapped_column(String(36), nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("owner_id", "token", name="uq_production_order_drafts_owner_token"),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name="ck_production_order_drafts_payload_object"
        ),
        CheckConstraint("char_length(btrim(token)) >= 1", name="ck_production_order_drafts_token"),
        # The one list there is: a person's own, newest change first.
        Index(
            "ix_production_order_drafts_owner_updated",
            "owner_id",
            sa_text("updated_at DESC"),
        ),
    )


class ProductionOrderItem(Base):
    """One article in an order and how many of it.

    No «made» counter: made, through «ВТК» and spoiled are counted from the
    order's units, the one place the floor writes to. One row per article --
    a second line of the same article is a change of this row's quantity.
    """

    __tablename__ = "production_order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_production_order_items_order", ondelete="CASCADE"
        ),
        nullable=False,
    )
    # RESTRICT: a card that was ordered keeps its name on the order.
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "battery_configs.id", name="fk_production_order_items_battery", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0", nullable=False)

    battery: Mapped["BatteryConfig"] = relationship("BatteryConfig")

    __table_args__ = (
        UniqueConstraint("order_id", "battery_id", name="uq_production_order_items_order_battery"),
        CheckConstraint("quantity BETWEEN 1 AND 100000", name="ck_production_order_items_quantity"),
        # «ЗВ-1»: the target of the shipment's composite key, so the schema
        # says a shipped article is that order's own.
        UniqueConstraint("id", "order_id", name="uq_production_order_items_id_order"),
    )


class ProductionOrderTruck(Base):
    """One truck that left with part of an order, and its waybill («ЗВ-6»).

    `number` counts an order's trucks from 1 and is never reused, so the page's
    «Відправка № 3» names the same truck forever, voided or not. The waybill number is
    optional when the truck leaves and may be added later; its files are rows
    of `production_order_files` with kind `waybill`. `(id, order_id)` is unique
    so a shipment row and a file can point at a truck of their own order only.
    """

    __tablename__ = "production_order_trucks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_production_order_trucks_order", ondelete="CASCADE"
        ),
        nullable=False,
    )
    number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    waybill_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    waybill_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    waybill_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("order_id", "number", name="uq_production_order_trucks_order_number"),
        UniqueConstraint("id", "order_id", name="uq_production_order_trucks_id_order"),
        CheckConstraint("number >= 1", name="ck_production_order_trucks_number"),
        # A waybill number is either absent or says something.
        CheckConstraint(
            "waybill_number IS NULL OR char_length(btrim(waybill_number)) >= 1",
            name="ck_production_order_trucks_waybill",
        ),
        # «ЗВ-10»: the register of every truck reads newest first by this key.
        Index("ix_production_order_trucks_sent", sa_text("sent_at DESC"), sa_text("id DESC")),
    )


class ProductionOrderShipment(Base):
    """One article on one truck: how many of an order went out, by whom («ЗВ-1»).

    Shipped, on the shelf and remaining are never stored: they are the sum of
    the live rows against the scan log, read on every request. `(item_id,
    order_id)` points at the item's own `(id, order_id)`, so a row cannot name
    another order's article. Nothing is deleted: a wrong row is voided with a
    reason, and the order it closed opens again.
    """

    __tablename__ = "production_order_shipments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_production_order_shipments_order", ondelete="CASCADE"
        ),
        nullable=False,
    )
    item_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # The truck the row left on («ЗВ-6»); `(truck_id, order_id)` points at the
    # truck's own `(id, order_id)`.
    truck_id: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    shipped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    shipped_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workers.id", name="fk_production_order_shipments_shipped_by", ondelete="SET NULL"
        ),
        nullable=True,
    )
    shipped_by_name: Mapped[str] = mapped_column(String(120), server_default="", nullable=False)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workers.id", name="fk_production_order_shipments_voided_by", ondelete="SET NULL"
        ),
        nullable=True,
    )
    voided_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (
        # NO ACTION, checked at the end of the statement: deleting an order
        # takes its items and its shipments together, while removing one
        # article that has a shipment is refused.
        ForeignKeyConstraint(
            ["item_id", "order_id"],
            ["production_order_items.id", "production_order_items.order_id"],
            name="fk_production_order_shipments_item",
        ),
        ForeignKeyConstraint(
            ["truck_id", "order_id"],
            ["production_order_trucks.id", "production_order_trucks.order_id"],
            name="fk_production_order_shipments_truck",
        ),
        CheckConstraint(
            "quantity BETWEEN 1 AND 100000", name="ck_production_order_shipments_quantity"
        ),
        # A void carries its reason; a live row carries none (`ck_premium_payouts_void`).
        CheckConstraint(
            "(voided_at IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND void_reason IS NOT NULL "
            "AND char_length(btrim(void_reason)) >= 1)",
            name="ck_production_order_shipments_void",
        ),
        # Every read sums an order's live rows.
        Index(
            "ix_production_order_shipments_order_live",
            "order_id",
            "item_id",
            postgresql_where=sa_text("voided_at IS NULL"),
        ),
        Index("ix_production_order_shipments_truck", "truck_id"),
    )


class ProductionOrderRevision(Base):
    """One correction of an order, as the diff the notification words.

    `changes` is `[{field, battery_id?, old, new}]`. Revision 0 is the order
    as placed; each «Виправити» writes the next number.
    """

    __tablename__ = "production_order_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_production_order_revisions_order", ondelete="CASCADE"
        ),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    changed_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workers.id", name="fk_production_order_revisions_changed_by", ondelete="SET NULL"
        ),
        nullable=True,
    )
    changed_by_name: Mapped[str] = mapped_column(String(120), server_default="", nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    changes: Mapped[Any] = mapped_column(
        JSONB, server_default=sa_text("'[]'::jsonb"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "order_id", "revision", name="uq_production_order_revisions_order_revision"
        ),
        CheckConstraint("revision >= 0", name="ck_production_order_revisions_revision"),
    )


class ProductionOrderFile(Base):
    """A file hung on an order: the invoice first, anything else beside it.

    In the database like `catalog_media`, so the nightly dump carries it and
    there is no second thing to back up. 5 MiB a file, ten an order (the
    second is the service's count); 10 MiB since «ЗВ-16». The type is read
    from the bytes when the file arrives, never from its name; `data` is
    deferred so the order page's list of files loads no bytes. A truck's
    waybill scan is a file of kind `waybill` with its `truck_id` («ЗВ-6»):
    three live a truck, outside the ten.
    """

    __tablename__ = "production_order_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_production_order_files_order", ondelete="CASCADE"
        ),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    truck_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    filename: Mapped[str] = mapped_column(String(160), nullable=False)
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    uploaded_by_name: Mapped[str] = mapped_column(String(120), server_default="", nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # «ЗВ-16»: a waybill scan taken off with its reason. A status, never a
    # delete («Ш»): the bytes stay, the file stays listed struck through, and
    # it leaves the three a truck holds and the register's clip.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('invoice', 'other', 'waybill')", name="ck_production_order_files_kind"
        ),
        # A waybill belongs to a truck, and only a waybill does.
        CheckConstraint(
            "(kind = 'waybill') = (truck_id IS NOT NULL)",
            name="ck_production_order_files_waybill_truck",
        ),
        CheckConstraint("size_bytes BETWEEN 1 AND 10485760", name="ck_production_order_files_size"),
        # Only a truck's scan is taken off, and it says why; a live file says nothing.
        CheckConstraint(
            "(voided_at IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND truck_id IS NOT NULL AND void_reason IS NOT NULL "
            "AND char_length(btrim(void_reason)) >= 1)",
            name="ck_production_order_files_void",
        ),
        ForeignKeyConstraint(
            ["truck_id", "order_id"],
            ["production_order_trucks.id", "production_order_trucks.order_id"],
            name="fk_production_order_files_truck",
        ),
        Index("ix_production_order_files_order", "order_id"),
        Index("ix_production_order_files_truck", "truck_id"),
    )


class Shift(Base):
    __tablename__ = "shifts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    # Left nullable on purpose. A shift with no foreman is still read by the
    # evening export, so its timesheet still reaches payroll -- which means the
    # migration could neither delete such rows nor invent an owner for them, and
    # a constraint a migration cannot satisfy is a backend that will not start.
    #
    # SET NULL, not RESTRICT (owner decision D-4): RESTRICT forced
    # remove_worker to delete the shifts first, and the shift CASCADE took the
    # whole crew's timesheet and output with it. An orphaned shift keeps every
    # crew row and still reaches payroll.
    foreman_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL")
    )
    # A NULL status is skipped by `WHERE status = 'closed'`, so the shift is
    # never exported and never reported missing either.
    status: Mapped[str] = mapped_column(
        String, default="draft", server_default="draft", nullable=False
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Bumped by every attendance/output edit the tablet autosaves. The director
    # panel reads it as «Бригадир в процесі: остання дія HH:MM» -- submitted_at
    # alone could not tell an untouched draft from one being actively filled.
    last_activity_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when this shift is pulled back out of `exported` to be corrected;
    # cleared when it is exported again. This is the only thing that separates
    # "closed, waiting for its first export" from "closed again after a
    # correction", and the two must not be confused: the hourly
    # catch_up_missed_exports would otherwise pick the date up and ship a file
    # on its own, mid-correction and unasked.
    #
    # Deliberately not a fourth status value: `exported` is tested in fourteen
    # places across six modules, and every one of them would have to learn the
    # new name. A nullable column changes two queries.
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # «Х-10» (29.10.2026): the date's management correction — the one shift a
    # director's, shift lead's or programmer's override lands in when no shift
    # holds the person and the actor's own is a draft with a crew in it. No
    # foreman (nobody hands it in), born `closed` so the export takes it, one
    # per date (`uq_shifts_management_date`). The foreman panel never opens it:
    # `get_or_insert_shift` looks a shift up by foreman_id, and NULL matches
    # nobody. Its rows are locked overrides, which the merge treats as settled.
    is_management: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )

    __table_args__ = (
        # The evening export and the catch-up for missed ones: WHERE date = ? AND status = ?
        Index("ix_shifts_date_status", "date", "status"),
        # One management correction per date; the writer inserts against it
        # with ON CONFLICT (services/own_shift.py).
        Index(
            "uq_shifts_management_date",
            "date",
            unique=True,
            postgresql_where=sa_text("is_management"),
        ),
        CheckConstraint(
            "NOT is_management OR (foreman_id IS NULL AND status IN ('closed', 'exported'))",
            name="ck_shifts_management_shape",
        ),
        # get_or_create_shift -- the hottest query in the foreman panel:
        # WHERE date = ? AND foreman_id = ?
        Index("ix_shifts_foreman_date", "foreman_id", "date"),
        # One shift per foreman per day.
        #
        # get_or_create_shift and process_offline_sync both did select-then-insert
        # with nothing behind it, and the tablet retries a queued report every
        # 30 s. The second row did not merely duplicate: both call sites read the
        # shift with scalar_one_or_none(), which raises MultipleResultsFound on
        # two rows -- so from that moment the panel answered 500 to every open
        # and every close, for that foreman, for that day, with no way out from
        # the UI.
        UniqueConstraint("foreman_id", "date", name="uq_shifts_foreman_date"),
        CheckConstraint(
            "status IN ('draft', 'closed', 'exported')",
            name="ck_shifts_status",
        ),
    )


class Attendance(Base):
    __tablename__ = "attendances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    shift_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("shifts.id", ondelete="CASCADE")
    )
    # SET NULL, matching work_logs.worker_id (owner decision D-3): deleting a
    # worker used to destroy their hours for any not-yet-exported shift while
    # their piece-rate output survived. Readers outerjoin and show the row as
    # «Видалений працівник».
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    # The defaults say "present for a full day", which is what the panel assumes
    # when it opens a shift. The migration backfilled existing NULLs to 0/false
    # instead -- not the same question: that is what consolidate_attendance
    # already reads a NULL as (`r["hours"] or 0`), so the backfill changed no
    # payroll figure.
    is_present: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    hours: Mapped[int] = mapped_column(Integer, default=9, server_default="9", nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    # 🔥 Reason for absence (sick leave, unpaid leave and so on)
    absence_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    edited_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )

    # Written by the act of a foreman submitting his own shift, not by a person
    # deciding about him. A foreman is excluded from his own roster, so his
    # presence exists only as this auto row -- and the payroll merge lets any
    # deliberate mark from someone else outrank it (core/timesheet.py). Every
    # manual write path resets this to false.
    is_auto_self: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )

    # A foreman's note on the mark («запізнився на годину»), visible to
    # everyone who marks and concatenated into the «Коментарі» export column.
    # Write convention at the API boundary: absent field = leave alone, empty
    # string = clear — so flipping a switch never eats an existing note.
    comment: Mapped[str | None] = mapped_column(String, nullable=True)

    # The post held when this mark was made. `workers.specialization` moves on
    # promotion; payroll must not — a person promoted on the 15th was repriced
    # for the whole month at the new post's rate (audit H-2). Every write path
    # stamps it; the salary report prices each day by its own stamp and falls
    # back to the live post only when the stamp is NULL.
    spec_code: Mapped[str | None] = mapped_column(String, nullable=True)

    # When this mark was last decided. Added on the owner's instruction of
    # 19.08.2026: the HR calendar has to say who marked a person AND when.
    #
    # The board used to answer «коли» with `shifts.submitted_at` — the moment a
    # whole statement was handed in, identical for all fifty rows in it, and
    # NULL for a draft. That is a fact about the shift, not about the person.
    #
    # Nullable, with a server default. The default covers every plain INSERT,
    # including ones written after this; ON CONFLICT DO UPDATE does not re-apply
    # defaults, so each of the four update paths sets it by hand. It stays
    # nullable because history has rows whose time is genuinely unknown — the
    # backfill in e4a9c7b2f651 takes what the shift can tell it and invents
    # nothing for the rest.
    marked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=True
    )

    # Stamped by «Перезаписати явку в усіх бригадирів» and by nothing else.
    #
    # Since «Х-8» (07.10.2026) it writes into the shifts that already hold the
    # person, else the actor's own shift of the date.
    #
    # The button used to write its value into every shift of the date and then
    # lose to the next /sync-shift: the foreman panel autosaves, its payload
    # carries his own mark, and the ON CONFLICT DO UPDATE had no guard. The
    # director's decision was gone within seconds, silently, and the day fell
    # back to whoever submitted last. Both writers now skip a locked row
    # (foreman_service), and the merge returns its value as settled rather than
    # minimising against it (core/timesheet.py). Cleared only by deleting the
    # row — «Скинути явку за ДАТУ» — or by a second override.
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # SET NULL, like every other actor column here: deleting a director must not
    # unlock the days they settled, only forget whose signature it was.
    locked_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        # A shift's timesheet is read in full for every report and every panel opening.
        Index("ix_attendances_shift_worker", "shift_id", "worker_id"),
        # One person's attendance history (worker profile, payroll).
        Index("ix_attendances_worker_id", "worker_id"),
        # One timesheet row per worker per shift.
        #
        # get_or_create_shift reads the worker ids already present and inserts the
        # rest; update_attendance looks for a row and inserts one if it finds
        # none. Two of either, concurrently, produced two rows for one worker --
        # and the payroll merge reads that as two foremen disagreeing about the
        # same person, which is a different day's pay.
        UniqueConstraint("shift_id", "worker_id", name="uq_attendances_shift_worker"),
        # Hours are hours. Nothing stopped a slip of the finger putting 99 into
        # payroll; the HTTP boundary checks this, and everything that is not an
        # HTTP request did not.
        CheckConstraint("hours >= 0 AND hours <= 24", name="ck_attendances_hours"),
        CheckConstraint("minutes >= 0 AND minutes <= 59", name="ck_attendances_minutes"),
    )


# 🔥 NEW TABLE: audit log (tracking what directors do)
class AttendanceAudit(Base):
    __tablename__ = "attendance_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    attendance_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("attendances.id", ondelete="CASCADE")
    )
    director_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL")
    )  # Who made the change

    old_is_present: Mapped[bool | None] = mapped_column(Boolean)
    new_is_present: Mapped[bool | None] = mapped_column(Boolean)
    old_hours: Mapped[int | None] = mapped_column(Integer)
    new_hours: Mapped[int | None] = mapped_column(Integer)
    old_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    new_reason: Mapped[str | None] = mapped_column(String, nullable=True)

    changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (Index("ix_attendance_audit_attendance_id", "attendance_id"),)


class VoidedAttendance(Base):
    """A mark «Скинути явку» removed, kept with who removed it and when («Ш-6»).

    The owner's rule of 16.10.2026 is that nothing is deleted. Both director
    resets still DELETE the day's `attendances` — the live table has a unique
    key three write paths upsert against and fourteen readers in the payroll
    path, and a status on the live row would have turned every one of them
    into a filter. So the reset copies first, here, and deletes after.

    Every column of `attendances` except `id`, same name and type —
    `tests/test_voided_history.py` compares the two column sets, so a column
    added to `attendances` fails that test until it is added here too — plus
    the void's own columns. No foreign key but `worker_id`: `shift_id` stays
    a plain integer because the shift may leave later, and the shift's date
    and foreman are copied beside it for the same reason.

    Read by nothing yet: the dossier's «Журнал» already lists what a reset
    removed (the history line names the marks), and this table is what a
    future screen or a script reads, like the restore of «Ш-2».
    """

    __tablename__ = "voided_attendances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # -- the columns of `attendances`, as they were ---------------------------
    shift_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    is_present: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False
    )
    hours: Mapped[int] = mapped_column(Integer, default=9, server_default="9", nullable=False)
    minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    absence_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    edited_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_auto_self: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(String, nullable=True)
    spec_code: Mapped[str | None] = mapped_column(String, nullable=True)
    marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # -- the void ---------------------------------------------------------------
    # `attendances.id` of the row this was; nothing references it any more.
    original_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    # The shift's foreman when the mark was made, copied by name.
    shift_foreman_name: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    # The row's `attendance_audit` lines, frozen as a list of objects — the
    # CASCADE takes the live ones with the delete.
    audit: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sa_text("'[]'::jsonb")
    )
    voided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    voided_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    voided_by_name: Mapped[str] = mapped_column(String, nullable=False)
    # Which act removed it: one person's day, everybody's, a merge of two
    # cards of one person (the losing mark of a shift both cards had), or an
    # empty card removed with its absences and untouched prefills («ДЛ-1b»).
    reason: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "reason IN ('reset_worker', 'reset_day', 'merge', 'empty_card')",
            name="ck_voided_attendances_reason",
        ),
        # One person's voided days, the way a dossier screen would read them.
        Index("ix_voided_attendances_worker_date", "worker_id", "work_date"),
        Index("ix_voided_attendances_voided_at", "voided_at"),
    )


class AttendanceReset(Base):
    """
    The tombstone that makes «Скинути явку» stick.

    Deleting Attendance rows alone cannot work: get_or_create_shift re-inserts
    the present-9h default on every panel open, and the shift submit re-inserts
    the foreman's auto-self row. A row here means "a director erased this
    worker's day — do not auto-recreate it": the default insert and the
    auto-self write skip tombstoned (worker, date) pairs, and an offline
    tablet's sync replay drops its marks for them. Only a deliberate new mark
    from a live foreman PUT clears the tombstone.
    """

    __tablename__ = "attendance_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # SET NULL like attendances.worker_id (owner decision D-3): deleting the
    # worker keeps the fact a reset happened. A NULL row matches no consult
    # query, which is correct — a deleted worker gets no auto rows anyway.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Denormalized on purpose: the row must keep naming the director even
    # after their account is gone.
    reset_by_name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        # Doubles as the index behind every consult (WHERE worker_id AND
        # work_date). One tombstone per worker per day; a repeat reset
        # refreshes it via pg_insert ON CONFLICT DO UPDATE.
        UniqueConstraint("worker_id", "work_date", name="uq_attendance_resets_worker_date"),
    )


class AttendanceHistory(Base):
    """
    The dossier's «Історія змін явки»: who rewrote whose day.

    AttendanceAudit cannot serve this — it is keyed by attendance_id, so it
    CASCADE-dies with the row it audits (a reset deletes the rows it would
    describe), and it names no worker once the row is gone. This table is
    keyed by worker and survives every DELETION: the director stays on record
    («щоб можна було знайти крайнього») after the marks, the shift, or the
    director's own account are gone.

    It survives TIME too. From 03.09.2026 to «Ш-1» (owner, 16.10.2026)
    `purge_worker_journal` aged this table out at sixty days on the same clock
    as `worker_journal`; «Ш-1» removed the purge — the site keeps everything for
    all time. On the attendance record itself the history shows for one day
    only; older entries are the dossier journal's to show.
    """

    __tablename__ = "attendance_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # SET NULL, like the tombstone: deleting the worker keeps the record of
    # what management did that day.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Denormalized: the entry must keep naming its actor after the account is gone.
    actor_name: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    # Ready-to-render Ukrainian summary, e.g. «перезаписав явку всіх бригадирів».
    # Composed at write time so the dossier never re-derives wording from
    # data that may since have changed.
    details: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        # The dossier reads one worker's entries newest-first.
        Index("ix_attendance_history_worker_created", "worker_id", "created_at"),
        # A closed vocabulary because the dossier renders by it. «override» is
        # one foreman's mark rewritten, «override_all» the same decision
        # written into every shift of the date that holds the person, else the
        # actor's own («Х-8»).
        CheckConstraint(
            "action IN ('override', 'override_all', 'reset', 'reset_day')",
            name="ck_attendance_history_action",
        ),
    )


class WorkerJournalEntry(Base):
    """One line of the dossier's «Журнал»: what was done to this person, when.

    The tab used to filter the plant-wide action journal by name on the
    client — five hundred rows of everything, searched for a surname, with
    «Іваненко» catching every line that mentioned any «Іваненко». This table is
    keyed by the person instead, written in the same transaction as the
    change it describes (`services/worker_journal.record`, beside the
    AdminActionLog line, never instead of it), and read by one indexed query.

    Kept for all time since «Ш-1» (owner, 16.10.2026); until then
    `purge_worker_journal` forgot it at sixty days. The dual write is still a
    copy, not a move: the plant-wide journal is the record, this table is one
    person's view of it.

    `action_type` is an English code (the global rule: enum-like values in
    the database are English; Ukrainian is the UI's), and `details` is the
    ready-to-render Ukrainian sentence, composed at write time so the tab
    never re-derives wording from data that may since have changed — the
    same decision AttendanceHistory made above.
    """

    __tablename__ = "worker_journal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # SET NULL, like the tombstones above: deleting the card must not erase
    # the record of what management did — the purge is the only eraser here.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    # Denormalized: the entry must keep naming its actor after the account
    # is gone.
    actor_name: Mapped[str] = mapped_column(String, nullable=False)
    action_type: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # The tab reads one worker's entries newest-first; the purge reads
        # the other end of the same index.
        Index("ix_worker_journal_worker_created", "worker_id", "created_at"),
        # «Ж-14»: «Люди › Журнал» reads everybody's lines over a period,
        # newest first, which the per-person index above cannot serve.
        Index("ix_worker_journal_created", "created_at"),
        # A closed vocabulary because the tab renders an Ukrainian label per
        # code, and a typo'd writer would otherwise put an English token on a
        # director's screen. 'other' is the honest catch-all a repair or a
        # future writer can land on without lying more specifically.
        CheckConstraint(
            "action_type IN ('registration', 'post', 'rights', 'archive', "
            "'payout', 'profile', 'access', 'other')",
            name="ck_worker_journal_action",
        ),
    )


class WorkLog(Base):
    __tablename__ = "work_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # ondelete="CASCADE": without it, deleting a shift died with a ForeignKeyViolation,
    # and the nightly cleanup of old shifts rolled back every time.
    shift_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("shifts.id", ondelete="CASCADE")
    )

    # There used to be no foreign key at all, and workers are deleted permanently
    # (admin_service.remove_worker). So output rows were left pointing nowhere, and
    # an inner join with the reports silently hid them.
    # SET NULL keeps the fact of the output even with no person attached to it.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )

    # The foreman panel sent 0 here -- a reference to an order that does not exist.
    order_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("production_orders.id", ondelete="SET NULL"), nullable=True
    )

    battery_name: Mapped[str] = mapped_column(
        String, default="Невідомо", server_default="Невідомо", nullable=False
    )
    # No value CHECK here, unlike shifts.status and tx_type. Today every writer
    # passes TaskType.value, but this column has years of history written by code
    # that did not, and I cannot see the plant's data. A constraint whose repair
    # step would have to guess at production content is worse than no constraint:
    # the guess is silent and the migration failing is the factory not starting.
    # An unrecognised phase shows up in a report as its own column heading, which
    # is visible and harmless.
    task_type: Mapped[str] = mapped_column(String, nullable=False)
    # A negative amount would subtract from the shop's output and from the
    # material charged against it.
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    time_period: Mapped[str] = mapped_column(
        String, default="MORNING", server_default="MORNING", nullable=False
    )
    is_defect: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )

    # What went wrong and where it was caught. Both optional by owner decision
    # (18.08.2026): the amount is the figure the plant is judged on, and a
    # foreman who cannot name the cause must still be able to record the scrap.
    # A required field here would be answered with whatever is first in the list.
    #
    # No foreign key to defect_reasons on purpose. The reason is stored as the
    # text that was chosen, so retiring or renaming a dictionary entry cannot
    # reach back and alter what a past record says happened.
    defect_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    defect_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)

    __table_args__ = (
        # A shift's output: WHERE shift_id IN (...) -- in every report.
        Index("ix_work_logs_shift_id", "shift_id"),
        Index("ix_work_logs_worker_id", "worker_id"),
        CheckConstraint("amount >= 0", name="ck_work_logs_amount"),
        # Good output may not carry a scrap reason. Without this the two are
        # free to disagree, and the quality report would count a reason against
        # a row that was never a defect -- a figure nobody could trace back.
        # NULL-safe, so every historic row passes untouched.
        CheckConstraint(
            "is_defect = true OR (defect_reason IS NULL AND defect_stage IS NULL)",
            name="ck_work_logs_defect_fields",
        ),
    )


class PrintLog(Base):
    __tablename__ = "print_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="CASCADE")
    )
    printed_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )  # 🔥 Who pressed the button
    role: Mapped[str | None] = mapped_column(String)
    # Which trainee the labels were for, zero-padded like a worker's code («021»).
    # A trainee has no worker card -- a trial day is not a hire -- so such a row
    # carries worker_id NULL and would otherwise read as «Видалений/Невідомий»
    # in the director's journal. printed_by_id still names who pressed print.
    trainee_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # The leaderboard, the reports and the director's analytics sum this, so a
    # NULL or a negative here mis-states a worker's output.
    amount: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        # The fastest-growing table: one row per printed label.
        # (worker_id, timestamp) serves the per-worker reads over a period; it
        # was built for the wall kiosk's day count, retired with «СК-9b».
        Index("ix_print_logs_worker_ts", "worker_id", "timestamp"),
        # Print analytics over a period, and the shop leaderboard.
        Index("ix_print_logs_timestamp", "timestamp"),
        CheckConstraint("amount >= 0", name="ck_print_logs_amount"),
        # The two halves of a trainee print travel together or not at all. Written
        # NULL-safe with IS DISTINCT FROM so the years of rows with role NULL and
        # no trainee code pass without a repair pass.
        CheckConstraint(
            "(role = 'trainee' AND trainee_code IS NOT NULL) "
            "OR (role IS DISTINCT FROM 'trainee' AND trainee_code IS NULL)",
            name="ck_print_logs_trainee",
        ),
    )


# ... the older models ...

# The warehouse is a ledger of physical material, in kilogrammes, metres and
# pieces, that has to agree with the sum of its own movements for as long as the
# plant runs. It was `double precision`, and the evidence that this was wrong is
# in the code Phase 10 had to write:
#
#     STOCK_EPSILON = 1e-9  # below this, a delta is rounding noise
#
# The idempotent write-off compares what a shift has already been charged against
# what its output implies -- the same quantity, arrived at two ways -- and in
# binary floating point those are not equal. The epsilon was not a design
# decision, it was the workaround for the column type, and it is gone with it.
#
# 18 digits with 4 decimal places: a tenth of a gramme, up to ninety-nine
# trillion units. SQLAlchemy hands these back as Decimal, so the arithmetic
# downstream is exact too. The wire format is unchanged -- FastAPI encodes a
# Decimal as a JSON number. (A `response_model` declaring a Decimal field would
# serialise it as a string instead; none of the warehouse routes has one.)
QUANTITY = Numeric(18, 4)


# 🔥 ENTITY 1: warehouse materials
class Material(Base):
    __tablename__ = "materials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(
        String, unique=True, index=True, nullable=False
    )  # "18650 cells"
    unit: Mapped[str] = mapped_column(String, nullable=False)  # "pcs", "metres", "kg"
    # What kind of part this is — «Конектор», «Балансир», «Провід» («Ж-1»). One
    # item master, not two: the owner's decision of 05.09.2026 was that a
    # battery's components ARE warehouse materials, so a battery card's bill of
    # material points at these rows and a second «Комплектуючі» directory never
    # gets to disagree with the shelf about how much of something there is.
    #
    # Nullable, and NULL is a real answer meaning «вид не вказано»: every
    # material on the plant today predates the dictionary, and a migration that
    # guessed a kind for them would be inventing a fact about the warehouse.
    #
    # RESTRICT so a kind some shelf still carries cannot be deleted out from
    # under it, CASCADE on update so renaming a kind's code reaches every
    # material at once — the shape `fk_battery_configs_weight_unit` already
    # uses for exactly the same reason.
    kind: Mapped[str | None] = mapped_column(
        String(40),
        ForeignKey(
            "material_kinds.code",
            name="fk_materials_kind",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        nullable=True,
    )
    # NOT NULL is not cosmetic here: a NULL reached `material.current_stock -= delta`
    # as `None - Decimal`, a TypeError inside the request that closes a shift.
    current_stock: Mapped[Decimal] = mapped_column(
        QUANTITY, default=0, server_default="0", nullable=False
    )

    __table_args__ = (
        # The stock of a physical material cannot be less than nothing. The
        # service checked this in Python against a value that was already stale
        # by the time it committed, so two concurrent issues could both pass the
        # check and still leave the shelf overdrawn.
        CheckConstraint("current_stock >= 0", name="ck_materials_stock_non_negative"),
    )


# 🔥 ENTITY 1b: what kind of part a material is
class MaterialKind(Base):
    """The dictionary behind `materials.kind`, built like Specialization (D-5).

    The warehouse list is one flat run of names in which a connector, a metre
    of wire and a roll of heat shrink look exactly alike, and the battery
    card's components picker has to group them into `<optgroup>`s to be usable
    at all. That grouping is the whole job of this table.

    A dictionary rather than a CHECK for the same reason posts and defect
    reasons are dictionaries: the seven seeded kinds are what the plant's own
    preparation workbooks and the 3D model between them name today, and the
    eighth arrives the day somebody starts fitting a part nobody here has seen.
    A CHECK would make that a deploy.

    `code` is an English slug and `label_uk` is what a person reads — the split
    f3b8d2c6a917 made for posts, for the same reason: the database stores no
    Cyrillic codes.
    """

    __tablename__ = "material_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label_uk: Mapped[str] = mapped_column(String(60), nullable=False)
    # The warehouse screen's own order, the way «Довідник посад» has one.
    # 9999 = «end of the list», which is what a raw SQL insert lands on.
    display_order: Mapped[int] = mapped_column(Integer, server_default="9999", nullable=False)
    # Retired rather than deleted, like a weight unit: fk_materials_kind is
    # RESTRICT, so a kind something still carries cannot be removed at all —
    # this is the way out that does not need to be.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_material_kinds_code"),
        CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_material_kinds_code_slug"),
    )


class Warehouse(Base):
    """One named room or corner the stock sits in («Ж-4a», c8f2a6d4e193).

    The plant had two warehouses in one hall and the system knew of none. A
    row here is a name a storekeeper picks from, a person who issues and
    records there, and the shelves (`material_stocks`) that say what lies on
    it. Never deleted (the shelves and the ledger RESTRICT it, «Ш»): switched
    off instead, which hides it from the pickers while its history stays.

    Exactly one row is the default — where the scan write-off and the
    foreman's book take from, and what every picker opens on. At most one by
    the partial unique index; at least one because the migration seeds it and
    the service moves the flag rather than clearing it; never inactive by
    `ck_warehouses_default_active`.
    """

    __tablename__ = "warehouses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    # Who issues and records here. SET NULL so a person's card can go without
    # taking the warehouse; the name stays, as on every row that names a person.
    keeper_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_warehouses_keeper", ondelete="SET NULL"),
        nullable=True,
    )
    keeper_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("name", name="uq_warehouses_name"),
        CheckConstraint("btrim(name) <> ''", name="ck_warehouses_name_not_blank"),
        CheckConstraint("NOT is_default OR is_active", name="ck_warehouses_default_active"),
        Index(
            "uq_warehouses_default",
            "is_default",
            unique=True,
            postgresql_where=sa_text("is_default"),
        ),
    )


class MaterialStock(Base):
    """How much of one material lies in one warehouse — the shelf («Ж-4a»).

    `materials.current_stock` stays the maintained total, because fifteen
    readers (the order's stock answer, the forecast, every screen) read it;
    every write moves the shelf AND the total in one transaction, through
    `services/warehouse_ledger.apply` and nothing else, so Σ shelves = total
    for every material. `scripts/check_stock_totals.py` is the gate that says
    so. Rows are created lazily by `INSERT … ON CONFLICT DO NOTHING` against
    the pair (invariant 8).
    """

    __tablename__ = "material_stocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # CASCADE: a shelf is a fact about the material, not a record of its own;
    # the ledger (RESTRICT) is what makes a material with history undeletable.
    material_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("materials.id", name="fk_material_stocks_material", ondelete="CASCADE"),
        nullable=False,
    )
    warehouse_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("warehouses.id", name="fk_material_stocks_warehouse", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[Decimal] = mapped_column(
        QUANTITY, default=0, server_default="0", nullable=False
    )

    __table_args__ = (
        UniqueConstraint("material_id", "warehouse_id", name="uq_material_stocks_pair"),
        CheckConstraint("quantity >= 0", name="ck_material_stocks_non_negative"),
        # One warehouse's shelves, in material order — the column of the table.
        Index("ix_material_stocks_warehouse_material", "warehouse_id", "material_id"),
    )


# 🔥 ENTITY 2: movement history (receipts / issues)
class MaterialTransaction(Base):
    __tablename__ = "material_transactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # RESTRICT: warehouse movement history is a financial record. A material with
    # transactions against it must not be deleted quietly.
    material_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("materials.id", ondelete="RESTRICT")
    )
    amount: Mapped[Decimal] = mapped_column(
        QUANTITY, nullable=False
    )  # Can be + (receipt) or - (issue/write-off)
    # 'IN' a receipt (+), 'OUT' issued to a person (−), 'RETURN' back from a
    # person (+), 'TRANSFER' one leg of a move between warehouses (− at the
    # source, + at the destination, the pair sharing `transfer_group`),
    # 'AUTO_SPEND' written off by a scan or the foreman's book (−).
    tx_type: Mapped[str] = mapped_column(String, nullable=False)
    comment: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # For example: "Written off for shift 2026-07-28" or "Delivered by supplier"
    # Which shift's output caused this movement. Set on AUTO_SPEND only; manual
    # receipts and issues have no shift and stay NULL.
    #
    # This is what makes a re-sent shift report safe. The tablet's offline queue
    # retries a report whenever the response was lost -- which says nothing about
    # whether the server committed -- and each arrival used to deduct the same
    # material again. The already-charged quantity is now a fact that can be read
    # back per shift, so a repeat applies the difference (usually zero) instead.
    #
    # SET NULL rather than CASCADE: the ledger is a financial record that has
    # to outlive any shift. The nightly shift purge this was written against
    # left the code with «Ш-1» (16.10.2026); the rule stands for any delete.
    shift_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("shifts.id", ondelete="SET NULL"), nullable=True
    )
    # The order an arrival was booked for («У-6», «Довезено»), or the order of
    # the pack a scan wrote components off for («У-7»). SET NULL: the ledger
    # outlives the order the way it outlives the shift.
    order_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "production_orders.id", name="fk_material_transactions_order", ondelete="SET NULL"
        ),
        nullable=True,
    )
    # The pack whose `assembled` scan wrote this row off («У-7»): which reel a
    # defective pack's strip came from. NULL on every other row.
    unit_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_units.id", name="fk_material_transactions_unit", ondelete="SET NULL"),
        nullable=True,
    )
    # Which warehouse's shelf moved («Ж-4a»). RESTRICT: a warehouse with
    # history is switched off, never deleted. Every row written before
    # c8f2a6d4e193 carries the default one, «Склад 1».
    warehouse_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("warehouses.id", name="fk_material_transactions_warehouse", ondelete="RESTRICT"),
        nullable=False,
    )
    # Who recorded the movement, and — for an issue or a return — who took or
    # brought it. The name beside each id is what the row says after the card
    # is gone (SET NULL), the way `admin_name` works in the journal. «—» on
    # every row older than c8f2a6d4e193: nobody wrote it down then.
    actor_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_material_transactions_actor", ondelete="SET NULL"),
        nullable=True,
    )
    actor_name: Mapped[str] = mapped_column(String(120), nullable=False)
    counterparty_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_material_transactions_counterparty", ondelete="SET NULL"),
        nullable=True,
    )
    counterparty_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The two legs of one transfer share this; NULL on every other row
    # (`ck_material_transactions_transfer_group`).
    transfer_group: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    material: Mapped["Material | None"] = relationship("Material")

    __table_args__ = (
        # The daily stock forecast computes 7 days of consumption per material.
        Index("ix_material_tx_material_ts", "material_id", "timestamp"),
        # "What has this shift already been charged?" -- read on the sync path,
        # inside the request that closes a shift.
        Index("ix_material_transactions_shift_id", "shift_id"),
        # What is already booked for an order, and the pack a write-off is
        # for. Partial: almost every row carries neither.
        Index(
            "ix_material_transactions_order_id",
            "order_id",
            postgresql_where=sa_text("order_id IS NOT NULL"),
        ),
        Index(
            "ix_material_transactions_unit_id",
            "unit_id",
            postgresql_where=sa_text("unit_id IS NOT NULL"),
        ),
        # This one is load-bearing. _charge_shift_for_output finds what a shift
        # has already been charged with `WHERE tx_type = 'AUTO_SPEND'`, so a
        # single row written as 'AUTO_SPENT' would be invisible to that query,
        # the shift would look uncharged, and the material would be deducted a
        # second time -- the Phase 10 bug, reintroduced by a typo that nothing
        # would have rejected. Unlike task_type, every writer of this column is
        # code in this repository, so the set is genuinely closed. Widened by
        # c8f2a6d4e193 («Ж-4a») in the deploy that ships the first writer of
        # the two new kinds.
        CheckConstraint(
            "tx_type IN ('IN', 'OUT', 'RETURN', 'TRANSFER', 'AUTO_SPEND')",
            name="ck_material_transactions_tx_type",
        ),
        # A return is from somebody; the name, because the id may be NULLed.
        CheckConstraint(
            "tx_type <> 'RETURN' OR counterparty_name IS NOT NULL",
            name="ck_material_transactions_return_counterparty",
        ),
        # A transfer leg, and only a transfer leg, belongs to a pair.
        CheckConstraint(
            "(tx_type = 'TRANSFER') = (transfer_group IS NOT NULL)",
            name="ck_material_transactions_transfer_group",
        ),
        # One warehouse's movements over a period — the history and the file.
        Index("ix_material_transactions_warehouse_ts", "warehouse_id", "timestamp"),
        # Every warehouse's movements over a period — «Рухи» with «усі склади»,
        # the file, and the morning forecast's seven days: a range on the
        # timestamp alone, which neither composite above can lead with.
        Index("ix_material_transactions_ts", "timestamp"),
        Index(
            "ix_material_transactions_transfer_group",
            "transfer_group",
            postgresql_where=sa_text("transfer_group IS NOT NULL"),
        ),
    )


class WarehouseSettings(Base):
    """The warehouse's switches, in one row («У-7»).

    `auto_spend_by_scan` moves the write-off from the foreman's book to the
    `assembled` scan: each pack writes off its own components the moment it
    exists. Off until an inventory count -- the switch is the director's on
    «Склад», never a migration's -- and while it is off the foreman's book
    charges as it always has; the two writers never run together. The
    singleton shape of `production_settings`, for its reason.
    """

    __tablename__ = "warehouse_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    auto_spend_by_scan: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (CheckConstraint("id = 1", name="ck_warehouse_settings_singleton"),)


# 🔥 ENTITY 3: bills of material (how much goes into one battery)
class BatterySpec(Base):
    __tablename__ = "battery_specs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # The card this line belongs to — the one key since «Ж-4e» (d6a2f8c4b519).
    # Until then a line also carried `battery_name`, the free-text string the
    # foreman book and the warehouse's `/specs` read it by, and the two had to
    # be kept equal on every write; a rename that missed one detached the card
    # from its materials. The migration linked every line by its name and
    # refused to guess at a name no card answered to.
    #
    # CASCADE: deleting a battery card deletes its bill of material — that is
    # already what `delete_battery_config` does, and the constraint is what
    # makes it true for anything else that ever writes here.
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_battery_specs_battery", ondelete="CASCADE"),
        nullable=False,
    )
    # CASCADE: a bill of material without its material is meaningless.
    material_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("materials.id", ondelete="CASCADE")
    )
    quantity_per_unit: Mapped[Decimal] = mapped_column(
        QUANTITY, nullable=False
    )  # How much material one battery of this kind takes

    material: Mapped["Material | None"] = relationship("Material")

    __table_args__ = (
        # One line per material in a card's bill of materials.
        #
        # Both writers upsert or replace against this pair, and
        # _consumption_for_output sums *per spec row* -- so a duplicate here
        # does not show up as an error anywhere. It silently doubles the
        # material charged against every shift that builds that battery, for
        # as long as the duplicate exists.
        UniqueConstraint("battery_id", "material_id", name="uq_battery_specs_battery_material"),
        # A negative quantity would mean building a battery *produces* material.
        CheckConstraint("quantity_per_unit >= 0", name="ck_battery_specs_quantity_non_negative"),
        # «What is in this card» — every reader of this table comes in by the card.
        Index("ix_battery_specs_battery_id", "battery_id"),
    )


# 🔥 ENTITY 3d: the units a battery's weight may be given in
class WeightUnit(Base):
    """«кг», «г», «мг» — and whatever the owner adds next.

    The code IS what the sticker prints, so there is no second label column to
    drift away from it. A dictionary rather than free text on the battery card
    because a free-text unit is how «кг» and «Кг» become two units nobody meant
    to have; a dictionary rather than an enum because the owner asked outright
    to be able to add one (04.09.2026) and an enum would mean a deploy for it.
    """

    __tablename__ = "weight_units"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(12), nullable=False)
    # Retired rather than deleted, the way retired posts and defect reasons are:
    # a unit some card still carries must keep printing, it just stops being
    # offered. The FK below refuses the deletion outright -- this is the way out
    # that does not need one.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_weight_units_code"),
        # A unit is a token printed straight into an EZPL field: no whitespace,
        # no newline, and short enough that it cannot push the weight row off a
        # 65 mm roll on its own.
        CheckConstraint(r"code ~ '^[^[:space:]]{1,12}$'", name="ck_weight_units_code"),
    )


# 🔥 ENTITY 3e: whose cells these are
class CellManufacturer(Base):
    """«EVE», «Samsung», «Molicel» — the makers of the cells the plant buys.

    A dictionary and not a string on `battery_cells` because the foreman's
    tablet filters the battery list by manufacturer, and until «Ж-1» those filter
    chips were three literals in `BatteryPicker.tsx` — one of which matched no
    card at all. Chips built from a table cannot go stale that way.

    `Li-ion` is NOT a row here and must never become one (owner, 05.09.2026).
    Every cell this plant uses is lithium-ion, so a «manufacturer» spelled that
    way would give every battery two manufacturers at once and the directory
    would stop answering the one question it exists for — whose cells are
    these. Chemistry is `battery_cells.chemistry`, a column of its own.
    """

    __tablename__ = "cell_manufacturers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # An English slug, transliterated from what was typed the way
    # `core/spec_registry.py` does it for posts: the database stores no
    # Cyrillic codes, and this one is a foreign key target besides.
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    # The name as it is written on the datasheet and on the chip — «EVE», not
    # «еве». Unique in its own right: two rows spelled the same are how a
    # filter chip silently splits one manufacturer's cards into two piles.
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    display_order: Mapped[int] = mapped_column(Integer, server_default="9999", nullable=False)

    __table_args__ = (
        UniqueConstraint("code", name="uq_cell_manufacturers_code"),
        UniqueConstraint("name", name="uq_cell_manufacturers_name"),
        CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_cell_manufacturers_code_slug"),
        # A blank name would draw an empty filter chip on the tablet, and a
        # newline is a command to a label printer wherever this ends up being
        # printed. Both are cheaper to refuse here than to find later.
        CheckConstraint(
            r"btrim(name) <> '' AND name !~ '[\r\n]'",
            name="ck_cell_manufacturers_name_not_blank",
        ),
    )


# 🔥 ENTITY 3f: the cell an article is built from
class BatteryCell(Base):
    """One kind of cell — «EVE50E», «50S», «P42A» — and what it can do.

    `code` is the third field of every battery article
    (`PRO-6S3P-21700-EVE50E-01`), which is what makes this table the directory
    the constructor picks from rather than free text on the card: a cell code
    typed twice two ways is two batteries in every report.

    The four electrical columns are nullable and ship empty. They are what the
    label lines «Ємність», «Напруга», «Струмовіддача» are computed from in the
    card editor, so a cell without them offers no «Підставити з конструктора»
    at all — the panel says which cell is missing which value instead of
    printing a number nobody measured.
    """

    __tablename__ = "battery_cells"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Seven characters, because the article has to fit a 58x40 sticker and
    # `SPEC_TITLE_MAX` is 27 measured against `plan_label`. The longest code
    # the plant buys today is «EVE50E» at six.
    code: Mapped[str] = mapped_column(String(7), nullable=False)
    # NULLABLE, and the reason is two different real cases rather than
    # laziness. The prismatic cards the plant already builds
    # («PRO-6S1P-SHP320-35AH-01» and its two siblings) carry cells whose maker
    # nobody here has written down — the workbook bands them by chemistry — and
    # the migration's capture path lifts an unknown code out of a legacy
    # article with no manufacturer to attach to it either. Both render as
    # «Виробник не вказано» and are named later by a row typed into the panel,
    # not by a guess made in SQL.
    manufacturer_code: Mapped[str | None] = mapped_column(
        String(40),
        ForeignKey(
            "cell_manufacturers.code",
            name="fk_battery_cells_manufacturer",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        nullable=True,
    )
    # The maker's own part number, e.g. «INR21700-50E». Long form, next to the
    # short `code` the article uses; the two are not derivable from each other.
    model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # «21700», «18650» — and, since 05.09.2026, «SHP320» and «SY330» as well.
    # Letters and up to eight characters because three of the plant's own cards
    # are the prismatic band, whose form factor is not a diameter and a height.
    form_factor: Mapped[str] = mapped_column(String(8), nullable=False)
    # «Li-ion», «LiFePO4». What the workbook was banding rows by; a column and
    # not a manufacturer, see CellManufacturer above.
    chemistry: Mapped[str | None] = mapped_column(String(20), nullable=True)
    capacity_mah: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nominal_voltage_mv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_discharge_ma: Mapped[int | None] = mapped_column(Integer, nullable=True)
    datasheet_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # The shelf this cell is bought onto. Nothing in «Ж-1» reads it: it is
    # the declared attach point for «Ж-4», which adds S x P of it to a battery's bill
    # of material automatically, and it is here now because a link between a
    # cell and stock has nowhere else it could honestly live. SET NULL — the
    # cell is still a cell after the warehouse row is deleted.
    material_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("materials.id", name="fk_battery_cells_material", ondelete="SET NULL"),
        nullable=True,
    )
    # Retired rather than deleted, like a weight unit and a post: cards already
    # built on this cell must keep their article, they simply stop being
    # offered in the constructor. The migration's capture path writes rows
    # false on purpose — a code lifted out of a legacy name is evidence that
    # such a cell existed, never permission to build new cards on it.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_battery_cells_code"),
        # The same character class the article grammar uses for this field, so
        # a cell that cannot appear in an article cannot be entered at all.
        CheckConstraint("code ~ '^[A-Z0-9]{1,7}$'", name="ck_battery_cells_code"),
        CheckConstraint("form_factor ~ '^[A-Z0-9]{3,8}$'", name="ck_battery_cells_form_factor"),
        # Zero capacity is not a cell and a negative one is not a number. NULL
        # is the honest «nobody has typed it in yet» and is what the seeds are.
        CheckConstraint(
            "capacity_mah IS NULL OR capacity_mah > 0", name="ck_battery_cells_capacity"
        ),
        CheckConstraint(
            "nominal_voltage_mv IS NULL OR nominal_voltage_mv > 0",
            name="ck_battery_cells_voltage",
        ),
        CheckConstraint(
            "max_discharge_ma IS NULL OR max_discharge_ma > 0",
            name="ck_battery_cells_discharge",
        ),
    )


# 🔥 ENTITY 4: battery configuration (master data)
class BatteryColorGroup(Base):
    """A named colour batteries are drawn in on every picker («Ж-8»).

    «Samsung» green, «EVE» graphite: a director edits the list in
    «Батареї → Кольори», and a card joins a group by `color_group_id`.
    What a screen actually paints is `core.battery_colors.effective_color` —
    the card's own colour, else this one shaded by the card's revision.
    """

    __tablename__ = "battery_color_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    # Lower-case `#rrggbb` and nothing else: the browser's colour input writes
    # exactly that, and one spelling means one comparison everywhere.
    color: Mapped[str] = mapped_column(CHAR(7), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_kyiv, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("color ~ '^#[0-9a-f]{6}$'", name="ck_battery_color_groups_color"),
        CheckConstraint(
            "char_length(btrim(name)) > 0", name="ck_battery_color_groups_name_not_blank"
        ),
        # «Samsung» and «samsung» are one group to a person reading the list.
        Index("uq_battery_color_groups_name", func.lower(sa_text("name")), unique=True),
    )


class BatteryConfig(Base):
    __tablename__ = "battery_configs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(
        String, unique=True, index=True, nullable=False
    )  # e.g. PRO-6S3P-21700-EVE50E-01
    norm: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # Target per shift

    # --- The article's parts («Ж-1», free since «Ж-1e») ---------------------
    # `name` is the identity and stays the identity: every work log, print row
    # and report joins on that string. Since «Ж-1e» (the owner, 28.10.2026) it
    # is any text, and these five columns are the card's own fields — read off
    # a name spelled by the scheme when a request carries none, kept as given
    # when it does, and allowed to disagree with the name («… (стрлк)» is the
    # same pack as «…-01»). `core/battery_article.py` says which is which.
    #
    # All five NULL together is a legal state and means «this card has no
    # parts». All five or none is `ck_battery_configs_parts_together`.
    cells_series: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cells_parallel: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Widened to eight characters and to letters on 05.09.2026: three of the
    # plant's own cards are the prismatic band («PRO-6S1P-SHP320-35AH-01» and
    # its two siblings), whose form factor is not four or five digits.
    form_factor: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # No ON UPDATE, deliberately, and this is the one FK in the file that says
    # so out loud. A cascade here would silently move `cell_code` while `name`
    # stayed as it was, and every card built on the cell would stop being
    # spelled by the scheme without anybody having touched it. The cell editor
    # refuses a code change instead, because a cell's code is part of every
    # article built on it.
    cell_code: Mapped[str | None] = mapped_column(
        String(7),
        ForeignKey("battery_cells.code", name="fk_battery_configs_cell", ondelete="RESTRICT"),
        nullable=True,
    )
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # The welding norm, beside `norm`, which is the soldering one. Nullable and
    # deliberately NOT defaulted to 1: `norm` reads 1 on all twelve live cards
    # because that is what the form shipped with, not because anybody timed a
    # shift, and the measured figures in the owner's workbook are nothing like
    # it. NULL means «не задана», and the journal sentence says that rather
    # than printing a number nobody stands behind.
    norm_weld: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # No assembly or testing norm («У-5b», 13.11.2026): the owner said only
    # welding and soldering have one. «У-5a»'s `norm_assemble` and `norm_test`
    # were dropped by 157880891d9a; assembly and testing keep their scans and
    # counts, never a share of a norm.

    # The six catalogue fields a director types by hand. They ship empty and
    # stay empty: the workbook they were specified against never arrived
    # (owner, 05.09.2026 — the delivery that did arrive shares exactly one of
    # its twenty column names), so there is nothing to import and a migration
    # may not invent. `ck_battery_configs_text_no_newlines` covers all six at
    # once, because any of them can end up in an EZPL field.
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    modification: Mapped[str | None] = mapped_column(String(120), nullable=True)
    options: Mapped[str | None] = mapped_column(String(200), nullable=True)
    geometry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cell_layout: Mapped[str | None] = mapped_column(String(120), nullable=True)
    video_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Three bench facts of the physical pack («Ж-3»): how far the power leads
    # stick out, how far the balancer lead does, and what strip the cells are
    # welded with. Nothing in the schema derives any of them.
    #
    # MILLIMETRES, as integers, while the panel shows centimetres. The
    # catalogue the importer reads writes «15 см», «7,5 см» and «10см» in one
    # column -- three spellings of two units -- so text would hand that
    # disagreement to every reader downstream, and a float would invite
    # arithmetic on a figure somebody took with a tape. In millimetres
    # «7,5 см» is exactly 75 and there is nothing left to round.
    wire_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    balancer_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Free text on purpose: «Никелированная, 0.20x10 2 слоя»,
    # «Никелевый кв. 0,2х21,5х30,5 мм» and «(без сварки)» are all real values
    # from the plant's own catalogue, and no dictionary anybody could seed
    # today would hold the third. It joins `ck_battery_configs_text_no_newlines` because it can
    # reach a label field like the six above it.
    weld_strip: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # The NUMBER only. It used to be the whole phrase, and on 04.09.2026 the
    # plant printed «Вага: 1,95 кг кг» for a month: two cards had been filled in
    # «1,95 кг» by hand and the sticker appends the unit itself. Nothing here
    # does arithmetic on this -- the label prints the characters -- so it stays
    # text and the CHECK below is what makes the unit impossible to type in.
    weight: Mapped[str | None] = mapped_column(String, nullable=True)
    # RESTRICT: a unit a card still carries may not be deleted out from under
    # it, or the sticker loses the half that gives the number meaning. CASCADE
    # on update so renaming the unit reaches every card at once.
    #
    # ONE unit column for all three weights below, and that is a decision
    # rather than an omission. Three unit dropdowns on one card are an
    # invitation to save «1,95 кг» beside «2100 г» and print both on the same
    # sticker — the same class of defect as the «кг кг» month this column was
    # created to end, only harder to spot because each field would be
    # internally consistent. One card, one unit; the form shows it once, beside
    # the net weight. `ck_battery_configs_weight_unit` is what enforces it.
    weight_unit: Mapped[str | None] = mapped_column(
        String(12),
        ForeignKey("weight_units.code", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=True,
    )
    # «вага брутто» and «вага короб» from the plant's own catalogue, under
    # copies of the rule above: the number and nothing else. Neither prints on
    # a sticker today — only the net weight does — so they are card data a
    # director reads, and the label tests must not move because of them.
    weight_gross: Mapped[str | None] = mapped_column(String, nullable=True)
    weight_box: Mapped[str | None] = mapped_column(String, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )  # If False, foremen do not see it

    # How many of this battery fit in one box. NULL means «nobody has said», and
    # the box-label form then asks -- which is different from 0, a value that
    # would divide an order into infinitely many boxes. The number on the card is
    # a default the person printing may override for one run.
    units_per_box: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Which of the two battery stickers this card prints by default («Р-19»,
    # owner 20.09.2026): `battery_small` (65 x 20) or `battery_spec` (58 x 40).
    # NULL is «не задано» -- the print tab asks -- and is what every card
    # carries until somebody chooses. The two label kinds and their bytes are
    # untouched; this only says which one the «Батареї» tab queues.
    preferred_label_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # «Ж-8»: the colour group the card is drawn in, and the card's own colour
    # that wins over it. SET NULL: deleting a group turns its cards neutral,
    # it never takes a card with it. The group is joined into every `select`
    # of a card (`lazy="joined"`, a many-to-one, so one LEFT JOIN and no extra
    # query) because every battery payload a screen renders carries `color`.
    color_group_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "battery_color_groups.id", name="fk_battery_configs_color_group", ondelete="SET NULL"
        ),
        nullable=True,
        index=True,
    )
    color_override: Mapped[str | None] = mapped_column(CHAR(7), nullable=True)

    # «Ж-1f» (owner, 30.10.2026): the card's own layout for its article on
    # every sticker. `label_title_break` is how many words print on the first
    # line (1..7, `ck_battery_configs_label_title_break`); `label_title_font`
    # a narrower internal face the article prints in, B or C
    # (`ck_battery_configs_label_title_font`), laid out by an upper bound on
    # its cell and tried as a ladder, C then B («Ж-1g»,
    # `label_render.BOUNDED_FONTS`). Both NULL is «Автоматично»,
    # which is every card until somebody chooses (`label_render.fit_title`).
    label_title_break: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    label_title_font: Mapped[str | None] = mapped_column(CHAR(1), nullable=True)
    color_group: Mapped["BatteryColorGroup | None"] = relationship(
        "BatteryColorGroup", lazy="joined"
    )

    # Ordered, so the label prints the lines in the order they were arranged.
    label_lines: Mapped[list["BatteryLabelLine"]] = relationship(
        "BatteryLabelLine",
        back_populates="battery",
        cascade="all, delete-orphan",
        order_by="BatteryLabelLine.position",
    )

    __table_args__ = (
        # Zero boxes hold zero batteries; a negative box is not a thing. NULL is
        # allowed and means the question has not been answered yet.
        CheckConstraint(
            "units_per_box IS NULL OR units_per_box > 0", name="ck_battery_configs_units_per_box"
        ),
        CheckConstraint(
            "preferred_label_kind IS NULL "
            "OR preferred_label_kind IN ('battery_small', 'battery_spec')",
            name="ck_battery_configs_preferred_label_kind",
        ),
        # The hard limiter the owner asked for after the «кг кг» stickers: a
        # number, optionally fractional, and nothing else. Three decimals is far
        # past what a scale in this shop reads and stops «1,000000001» reaching
        # a 65 mm roll. Both separators are accepted because the panel sends a
        # comma and a script somebody writes later will send a dot.
        CheckConstraint(
            r"weight IS NULL OR weight ~ '^[0-9]+([.,][0-9]{1,3})?$'",
            name="ck_battery_configs_weight",
        ),
        # The same rule for the other two weights, written out rather than
        # folded into one constraint over three columns: a card refused for its
        # gross weight must say «Вага брутто», not «one of your three weights».
        CheckConstraint(
            r"weight_gross IS NULL OR weight_gross ~ '^[0-9]+([.,][0-9]{1,3})?$'",
            name="ck_battery_configs_weight_gross",
        ),
        CheckConstraint(
            r"weight_box IS NULL OR weight_box ~ '^[0-9]+([.,][0-9]{1,3})?$'",
            name="ck_battery_configs_weight_box",
        ),
        # A number with no unit is not a weight, it is a rumour. The sticker
        # would have to guess, and guessing is what printed «кг кг». Widened
        # rather than duplicated when the other two weights arrived: one unit
        # serves all three (see `weight_unit` above), so the demand is that a
        # card carrying ANY weight has named the unit it is in.
        CheckConstraint(
            "(weight IS NULL AND weight_gross IS NULL AND weight_box IS NULL) "
            "OR weight_unit IS NOT NULL",
            name="ck_battery_configs_weight_unit",
        ),
        # S and P are counts of real objects, and the article grammar spells
        # them without a leading zero, so 1..99 is both the physical range and
        # exactly what `^[1-9][0-9]?$` can produce. NULL is the hand-named card.
        CheckConstraint(
            "cells_series IS NULL OR (cells_series BETWEEN 1 AND 99)",
            name="ck_battery_configs_cells_series",
        ),
        CheckConstraint(
            "cells_parallel IS NULL OR (cells_parallel BETWEEN 1 AND 99)",
            name="ck_battery_configs_cells_parallel",
        ),
        CheckConstraint(
            "form_factor IS NULL OR form_factor ~ '^[A-Z0-9]{3,8}$'",
            name="ck_battery_configs_form_factor",
        ),
        # 01..99, printed with two digits. Zero is not a revision and 100 does
        # not fit the two the article spells.
        CheckConstraint(
            "revision IS NULL OR (revision BETWEEN 1 AND 99)",
            name="ck_battery_configs_revision",
        ),
        CheckConstraint("norm_weld IS NULL OR norm_weld > 0", name="ck_battery_configs_norm_weld"),
        # EZPL is a line protocol and every one of these six can reach a label
        # field, so the rule belongs here and not only in the payload model —
        # the same argument as `ck_battery_label_lines_no_newlines`. A NULL
        # column makes the conjunction NULL, which satisfies a CHECK; a newline
        # in any one of them makes it false outright.
        CheckConstraint(
            "display_name !~ '[\\r\\n]' AND modification !~ '[\\r\\n]' "
            "AND options !~ '[\\r\\n]' AND geometry !~ '[\\r\\n]' "
            "AND cell_layout !~ '[\\r\\n]' AND video_url !~ '[\\r\\n]' "
            "AND weld_strip !~ '[\\r\\n]'",
            name="ck_battery_configs_text_no_newlines",
        ),
        # A lead length is a distance out of the case. Zero would say the lead
        # never leaves it and negative is not a thing; NULL is
        # «нікого не питали», which is what every card carries until
        # somebody measures.
        CheckConstraint(
            "wire_length_mm IS NULL OR wire_length_mm > 0",
            name="ck_battery_configs_wire_length",
        ),
        CheckConstraint(
            "balancer_length_mm IS NULL OR balancer_length_mm > 0",
            name="ck_battery_configs_balancer_length",
        ),
        # The five parts come together or not at all. Until «Ж-1e» this was
        # `ck_battery_configs_article_parts`, which also demanded that they
        # spell the name; the owner's «PRO-6S3P-21700-EVE50E-01 (стрлк)» of
        # 28.10.2026 is the card that demand refused, so only the all-or-none
        # half of it is left (`f3c8a1d6e924`).
        CheckConstraint(
            "(cells_series IS NULL AND cells_parallel IS NULL AND form_factor IS NULL "
            "AND cell_code IS NULL AND revision IS NULL) "
            "OR (cells_series IS NOT NULL AND cells_parallel IS NOT NULL "
            "AND form_factor IS NOT NULL AND cell_code IS NOT NULL AND revision IS NOT NULL)",
            name="ck_battery_configs_parts_together",
        ),
        # The name's shape, the schema's half of `normalise_name` and
        # `NAME_MAX` in `core/battery_article.py`: 1..48 characters, no
        # whitespace at either end, no run of it inside, no tab or line break
        # (a line break inside an EZPL field is a command to the printer).
        CheckConstraint(
            r"char_length(name) BETWEEN 1 AND 48 AND name !~ '^\s' AND name !~ '\s$' "
            r"AND name !~ '\s\s' AND name !~ '[\t\n\r\v\f]'",
            name="ck_battery_configs_name_shape",
        ),
        # No case-blind unique index beside `ix_battery_configs_name`, on
        # purpose: the plant may already hold a lower-case twin of a card, and
        # the only repair would be rewriting a `name`, which no migration here
        # may do. A new name that differs from a card's only in case is refused
        # by `director_batteries._name_clash`, naming that card.
        CheckConstraint(
            "color_override IS NULL OR color_override ~ '^#[0-9a-f]{6}$'",
            name="ck_battery_configs_color_override",
        ),
        # «Ж-1f»: the article's break and face (`label_render.TITLE_BREAK_MAX`,
        # `TITLE_FONTS`). Messages in CONSTRAINT_MESSAGES.
        CheckConstraint(
            "label_title_break IS NULL OR label_title_break BETWEEN 1 AND 7",
            name="ck_battery_configs_label_title_break",
        ),
        CheckConstraint(
            "label_title_font IS NULL OR label_title_font IN ('B', 'C')",
            name="ck_battery_configs_label_title_font",
        ),
    )


# 🔥 ENTITY 4b: the free-form lines printed on a battery's big label
class BatteryLabelLine(Base):
    """One «підпис: значення» row on the extended battery sticker.

    Rows rather than columns because the owner asked to be able to add the
    items themselves: «Конфігурація», «Ємність», «Напруга», «Струмовіддача»,
    «Елементи» are what today's labels happen to carry, not a schema.

    **An empty value means the line is not printed.** That is the automatic
    «with elements / without elements» the owner chose on 19.08.2026 — the row
    stays on the card so the wording is not lost, and simply disappears from the
    sticker until somebody fills it in.
    """

    __tablename__ = "battery_label_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # CASCADE: a label line without its battery is meaningless.
    battery_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("battery_configs.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(String, nullable=False, server_default=sa_text("''"))

    battery: Mapped["BatteryConfig"] = relationship("BatteryConfig", back_populates="label_lines")

    __table_args__ = (
        # One line per slot, so a reorder cannot leave two rows claiming the
        # same place and the label cannot print the same item twice.
        UniqueConstraint("battery_id", "position", name="uq_battery_label_lines_battery_position"),
        # EZPL is a line protocol: a \r or \n inside either field starts a new
        # command to the printer, up to and including a reset. The API also
        # rejects them, but a rule about what the data may be belongs here --
        # the graphic renderer is not the only thing that will ever read these.
        CheckConstraint(
            "label !~ '[\\r\\n]' AND value !~ '[\\r\\n]'",
            name="ck_battery_label_lines_no_newlines",
        ),
    )


# 🔥 ENTITY 4c: what a post earns per unit above the norm on this battery
class BatteryRoleBonus(Base):
    """One «посада → надбавка» row on a battery card.

    A hard battery is worth more per unit than an easy one, and how much more
    depends on which post built it — the welder's premium on a 6S3P is not the
    solderer's. Until now that was a number in somebody's head at the end of
    the fortnight.

    **Retired by «ПР-4» (07.11.2026).** These rows priced the piece bonus that
    was computed and never paid; the premium for exceeding the norm
    (`services/premium.py`, the day's percent over the day's pay) replaced it.
    Nothing reads them now and the card no longer edits them. They stay, as
    every business row does (the «Ш» rule): deleting them would erase what the
    plant once considered paying.

    Kopecks, not hryvnia, and integer like every other money column here: the
    owner's own example was «20,50», and two decimal places of a currency in a
    float is how a fortnight's total ends in 1 kopeck of disagreement with the
    sum of its days. The form takes hryvnia with a comma and converts.
    """

    __tablename__ = "battery_role_bonuses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # CASCADE: a bonus without its battery prices nothing.
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "battery_configs.id", name="fk_battery_role_bonuses_battery", ondelete="CASCADE"
        ),
        nullable=False,
    )
    # RESTRICT on delete, CASCADE on update — the house rule for a foreign key
    # into `specializations.code` (e5b2c8a41f36). A post somebody is still
    # being paid a premium for may not vanish silently; renaming its code has
    # to reach every card at once, because the code IS the join.
    specialization_code: Mapped[str] = mapped_column(
        String,
        ForeignKey(
            "specializations.code",
            name="fk_battery_role_bonuses_specialization",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        nullable=False,
    )
    bonus_kopecks: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        # One premium per post per battery. Two rows would be two answers to
        # one question, and «З-7» would have to pick one of them by accident.
        UniqueConstraint(
            "battery_id", "specialization_code", name="uq_battery_role_bonuses_battery_role"
        ),
        # A zero premium is «no premium», which is what deleting the row says
        # unambiguously; a negative one is a fine, and nobody asked for fines.
        CheckConstraint("bonus_kopecks > 0", name="ck_battery_role_bonuses_amount"),
    )


# 🔥 ENTITY 4d: what a card used to be called
class BatteryRename(Base):
    """Every time an article was corrected, and by whom.

    The article is immutable in the card (owner, 05.09.2026): a different
    battery is a new revision, and a typo is an explicit «Перейменувати» that
    repoints the bill of material and leaves past output under the old name.
    Which means the plant's reports legitimately carry two names for one
    product, and nothing in the database could say they were the same product.
    This table is the only thing that can.

    Its reader today is the card editor, which shows «Раніше: …» above the
    article. The by-name fold in the reports is deferred, but the record has to
    start accumulating now — it cannot be reconstructed later from anything.

    `battery_id` is SET NULL and both names are stored in full, the shape every
    tombstone in this schema uses: deleting the card must not delete the fact
    that it was once called something else.
    """

    __tablename__ = "battery_renames"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_battery_renames_battery", ondelete="SET NULL"),
        nullable=True,
    )
    old_name: Mapped[str] = mapped_column(String, nullable=False)
    new_name: Mapped[str] = mapped_column(String, nullable=False)
    renamed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # SET NULL with the name beside it, like the payouts and the worker
    # requests: who signed the rename outlives their card.
    renamed_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_battery_renames_worker", ondelete="SET NULL"),
        nullable=True,
    )
    renamed_by_name: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (
        # A rename that renames nothing is a mis-click that would put a
        # meaningless line in the card's history and a line in the journal.
        CheckConstraint("old_name <> new_name", name="ck_battery_renames_differ"),
        # The lookup this table exists for: «what is this old name now». Not
        # unique — one article can be corrected twice, and a name freed by a
        # rename can legitimately be given to a later card.
        Index("ix_battery_renames_old_name", "old_name"),
    )


# 🔥 ENTITY 4e: the picture or the 3D model a catalogue card carries
class CatalogMedia(Base):
    """One photograph or one 3D model, hung on a battery card, a cell or a material.

    A table of its own rather than a pair of columns on each of the three
    cards, and the reason is the one `WorkerPhoto` gives about the roster:
    `select(BatteryConfig)` runs on every foreman tablet when the battery
    picker opens, `select(Material)` runs on every warehouse screen, and a blob
    column would be dragged across the wire by every one of those queries
    whether or not anybody wanted to look at a picture. The optimised model
    measured on 05.09.2026 is 4,605,292 B; a list query that fetched it by
    accident would move four and a half megabytes per card. Nothing in this
    table is read unless a browser asks for the file itself.

    In Postgres rather than on a disk, which is the other half of the same
    decision. The only writable mount the backend has is `./Backend/logs`, and
    a file written there is lost the next time the image is rebuilt; the
    database has a nightly encrypted backup whose restore is verified in CI
    (docs/backups.md). A model a director uploaded once and cannot upload again
    -- the source export is 145,808,700 B and lives on his own machine -- is
    worth more than the bytes it costs to back it up.

    `sha256` is what makes the URL cacheable, the job `worker_photos.version`
    does for a face. The file is served with a long `Cache-Control` and
    `immutable`, so a replacement would otherwise stay invisible behind a
    browser cache for as long as the header says; the first sixteen hex
    characters of this digest are in the path, and replacing the model changes
    the digest, which is a different URL. The digest is of the DECOMPRESSED
    bytes on purpose: gzip is a transport detail, and re-compressing the same
    model at a different level must not read as a new file.

    `content_encoding` is why a 4.6 MB model costs 1.9 MB on the wire without
    touching nginx. The gzipped bytes are what is stored, and the response
    carries `Content-Encoding: gzip` verbatim -- so the saving costs no CPU per
    request, and `byte_size` below stays the number a person would see if they
    saved the file, not the number the column happens to hold.
    """

    __tablename__ = "catalog_media"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Three nullable owners with exactly one of them filled, rather than the
    # `(owner_kind, owner_id)` pair docs/database.md line 283 records as the
    # attach point. That pair cannot be a foreign key at all: it names three
    # tables from one column, so a battery card deleted from the panel would
    # leave a blob behind that nothing points at and no screen can reach, and
    # the nightly dump would carry it forever. Three real foreign keys with
    # CASCADE mean the media dies with the thing it describes, and
    # `ck_catalog_media_one_owner` is what keeps the shape a discriminated
    # union rather than three independent columns.
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_catalog_media_battery", ondelete="CASCADE"),
        nullable=True,
    )
    cell_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_cells.id", name="fk_catalog_media_cell", ondelete="CASCADE"),
        nullable=True,
    )
    material_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("materials.id", name="fk_catalog_media_material", ondelete="CASCADE"),
        nullable=True,
    )
    # «photo» or «model3d». A CHECK and not a PostgreSQL enum type, the house
    # rule stated at the top of this file: a CHECK is one statement to change
    # the day a datasheet or a video wants to live here too.
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # A photo is WebP. A model is the GZIPPED stamped GLB -- stamped, because
    # the layer code the viewer's checkboxes read is written into the glTF
    # `extras` by the server at upload and is never matched in the browser:
    # `GLTFLoader` sanitises node names, turning «JST XH2.54 7P» into
    # `JST_XH254_7P`, so a browser matching on the CAD name hides nothing and
    # reports no error at all.
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # «identity» or «gzip», stored as the value of the response header rather
    # than as a flag, so the serving path has nothing to translate and cannot
    # translate it wrongly. Photos are `identity`: WebP is already compressed
    # and gzip over it buys nothing but CPU.
    content_encoding: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=sa_text("'identity'")
    )
    # The DECOMPRESSED length, which is the only length anybody outside this
    # table asks about: the 6 MB upload limit is measured against it, the panel
    # prints it beside the file name, and the model-budget gate in CI reads it.
    # `octet_length(content)` would answer with the compressed size for a model
    # and the real size for a photo, which is two different questions wearing
    # one name.
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # WebP 512. For a photo it is the same picture made small enough to put a
    # hundred of on one screen; for a model it is a snapshot the browser takes
    # of the first framed view, because there is no renderer in the backend
    # image and there is deliberately no glTF library to add one. NULL means
    # the snapshot has not come back yet, and the card then shows the file name
    # rather than a broken frame.
    thumb: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    thumb_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # What the validator measured, kept because a refusal a director argues
    # with is unanswerable otherwise: the triangle count, the largest texture,
    # the extensions the file declares, the parts the classifier could not
    # place. A file that was accepted carries the same measurements, which is
    # what makes «ця модель була в нормі у вересні» a question with an answer.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # The checkbox manifest, battery models only: the seven layers, the
    # Ukrainian label of each and how many nodes it claimed. It is written once
    # at upload, by the same pass that stamps the `extras`, so the panel draws
    # its checkboxes from the database and never from a second classification
    # that could disagree with the file it is showing.
    layers: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # {"min": [x, y, z], "max": [x, y, z]} of the battery itself, so the viewer
    # never guesses the camera. Guessing was measured and is wrong here: the
    # owner's export carries the flat preparation layout beside the assembled
    # pack, so the scene bounding box is thirteen times the battery's width and
    # naive auto-framing draws the battery at a third of its size on a phone.
    frame_box: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # The name and not the id, the shape every tombstone in this schema uses:
    # who put a picture on a card outlives their account.
    uploaded_by_name: Mapped[str] = mapped_column(String, nullable=False)
    # Every row here is what the floor sees. A large model waiting to be
    # compressed or confirmed is a row of `catalog_media_jobs` instead («Р-25»,
    # redesigned 03.10.2026): the `status` column that stood here from
    # c3f8b1d6e295 on anticipated a second row per card and held «confirmed»
    # on every row the plant had, so it was dropped by the jobs migration.
    # The «Підтвердити» of `POST …/model3d/pending/confirm`, as a moment and a
    # name -- a director may confirm what the programmer uploaded. NULL on a
    # row the 6 MB path wrote: it was confirmed by being uploaded, and a second
    # date nobody pressed a button at would be invented.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Replacing a file is an UPDATE of this row and not a second row, so this
    # stamp answers «коли замінили» and the panel prints it beside the digest.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        # Exactly one owner. `num_nonnulls` counts the filled columns in one
        # expression, so a fourth owner one day is one word here rather than a
        # rewritten tangle of booleans -- and both failures it catches are
        # real: a row naming a battery AND a cell would be shown twice under
        # two different things, and a row naming none would be a blob no screen
        # can reach and no CASCADE can collect.
        CheckConstraint(
            "num_nonnulls(battery_id, cell_id, material_id) = 1",
            name="ck_catalog_media_one_owner",
        ),
        CheckConstraint("kind IN ('photo', 'model3d')", name="ck_catalog_media_kind"),
        # The two values the serving path knows how to put in the header. A
        # third one stored here would be sent to the browser verbatim, and the
        # file would arrive as bytes nothing can decode.
        CheckConstraint(
            "content_encoding IN ('identity', 'gzip')", name="ck_catalog_media_encoding"
        ),
        # A zero-byte file is not a file. It is what a cut upload leaves
        # behind, and it would be stored, hashed and served as a picture that
        # renders as nothing at all.
        CheckConstraint("byte_size > 0", name="ck_catalog_media_byte_size"),
        # Lower-case hex and exactly 64 of it, because the first sixteen
        # characters go into a URL path. `hexdigest()` produces exactly this
        # shape; anything else in this column is not a digest, and the cache
        # key would then be sixteen characters of whatever it is.
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_catalog_media_sha256"),
        # One photo and one model per card, per cell, per material -- and these
        # three are PLAIN unique constraints rather than partial indexes on
        # purpose. Postgres treats NULLs as distinct, so UNIQUE(battery_id,
        # kind) permits any number of rows whose `battery_id` is NULL, which is
        # every cell's and every material's media, while permitting exactly one
        # row per real battery id and kind. That is precisely the rule wanted,
        # it needs no `WHERE battery_id IS NOT NULL`, and unlike a partial
        # index it is a constraint the schema-contract test can see in
        # `pg_constraint` beside the CHECKs above.
        UniqueConstraint("battery_id", "kind", name="uq_catalog_media_battery_kind"),
        UniqueConstraint("cell_id", "kind", name="uq_catalog_media_cell_kind"),
        UniqueConstraint("material_id", "kind", name="uq_catalog_media_material_kind"),
        # A confirmation is a moment AND a name: half a stamp says nobody knows
        # who pressed the button.
        CheckConstraint(
            "(confirmed_at IS NULL) = (confirmed_by_name IS NULL)",
            name="ck_catalog_media_confirmed",
        ),
    )


# 🔥 ENTITY 4f: a large 3D model on its way to a card («Р-25»)
class CatalogMediaJob(Base):
    """One uploaded export, compressed by `services.model_worker` and confirmed by a person.

    A table of its own and not a second `catalog_media` row, so the promise
    the owner was given on 03.10.2026 -- the floor keeps the old model until
    somebody presses «Підтвердити» -- is the schema's and not a `WHERE` in six
    readers: nothing pending is in the table the tables and the kiosk read.
    The upload itself (up to 500 MB) never lands here; it is a file in the
    `model_spool` volume named by this row's id, and only the compressed
    result -- megabytes -- is stored, in the same shape `catalog_media` keeps.
    """

    __tablename__ = "catalog_media_jobs"

    # The primary key is the index (b7e3d9a2c614 created no extra one).
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The three owners of `catalog_media`, with the same CASCADE: a card
    # deleted while its model compresses takes the job with it.
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_catalog_media_jobs_battery", ondelete="CASCADE"),
        nullable=True,
    )
    cell_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_cells.id", name="fk_catalog_media_jobs_cell", ondelete="CASCADE"),
        nullable=True,
    )
    material_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("materials.id", name="fk_catalog_media_jobs_material", ondelete="CASCADE"),
        nullable=True,
    )
    # queued → processing → ready | failed. «done» is not a state: a confirmed
    # job is deleted in the transaction that writes `catalog_media`.
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=sa_text("'queued'")
    )
    # The bytes the uploader sent, printed back to him («… МБ у черзі») and
    # into the report beside the size the passes left.
    size_in: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_name: Mapped[str] = mapped_column(
        String(160), nullable=False, server_default=sa_text("''")
    )
    # The id is what the Telegram word needs; the name is the tombstone.
    uploaded_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_catalog_media_jobs_uploader", ondelete="SET NULL"),
        nullable=True,
    )
    uploaded_by_name: Mapped[str] = mapped_column(
        String(120), nullable=False, server_default=sa_text("''")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # How many times a worker claimed it. A model that kills the worker twice
    # is failed rather than claimed a third time (`MAX_ATTEMPTS`).
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=sa_text("0"))
    # The progress while it runs, then `prepare_model`'s measurements, the
    # sizes, the tool and the seconds -- or the refusal sentence.
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # The result, NULL until `ready`: what `catalog_media` will hold once
    # somebody confirms it.
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    byte_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    layers: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    frame_box: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(battery_id, cell_id, material_id) = 1",
            name="ck_catalog_media_jobs_one_owner",
        ),
        CheckConstraint(
            "status IN ('queued', 'processing', 'ready', 'failed')",
            name="ck_catalog_media_jobs_status",
        ),
        CheckConstraint("size_in > 0", name="ck_catalog_media_jobs_size_in"),
        # A ready job carries its result whole, and no other job carries any
        # of it: a confirm reads these three together.
        CheckConstraint(
            "(status = 'ready') = (content IS NOT NULL) "
            "AND (content IS NULL) = (sha256 IS NULL) "
            "AND (content IS NULL) = (byte_size IS NULL)",
            name="ck_catalog_media_jobs_result",
        ),
        CheckConstraint(
            "(status IN ('ready', 'failed')) = (finished_at IS NOT NULL)",
            name="ck_catalog_media_jobs_finished",
        ),
        # One job per card, PLAIN uniques for the reason `catalog_media` gives
        # (NULLs are distinct; the schema-contract test sees a constraint). The
        # upload route replaces the old job; these are the backstop for a race.
        UniqueConstraint("battery_id", name="uq_catalog_media_jobs_battery"),
        UniqueConstraint("cell_id", name="uq_catalog_media_jobs_cell"),
        UniqueConstraint("material_id", name="uq_catalog_media_jobs_material"),
    )


# The nine layer codes, written once for the three CHECKs below. They are the
# codes of `core.battery_layers.LAYERS` (q2 b, 07.11.2026: the nine are fixed),
# and `tests/test_catalog_tuning.py` holds the two lists equal.
LAYER_CODES_SQL = (
    "'cells', 'weld_strip', 'balancer', 'holder', 'power', 'insulation', 'solder', 'shell', 'other'"
)


# 🔥 ENTITY 4g: what a part of a model is called and where it belongs («Р-25g-a»)
class PartRule(Base):
    """A name or a layer a person gave a group of parts — the classifier's data.

    `scope` 'plant' is the plant's dictionary (keyed by the CAD name after
    `normalise`, the table «Р-25f» was going to be); 'card' is one battery's
    own (by name, by the CAD appearance `[Color …]`, or by one node of one
    file). `state` 'draft' is what the tuning screen saved and the tables do
    not see yet; «Показувати на столах» makes it 'live'. Nothing is deleted:
    a replaced or withdrawn rule gets `retired_at` (the batch «Ш» rule).
    """

    __tablename__ = "part_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(5), nullable=False)
    # The card a 'card' rule belongs to; NULL for the plant. CASCADE, as
    # `catalog_media.battery_id`: a card deleted (only ever one with no
    # history) takes its model and the rules about that model with it.
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_part_rules_battery", ondelete="CASCADE"),
        nullable=True,
    )
    match_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    match_key: Mapped[str] = mapped_column(String(300), nullable=False)
    # The digest of the file's binary chunk a 'node' rule's index points into.
    media_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    layer_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    name_uk: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String(5), nullable=False, server_default=sa_text("'draft'"))
    created_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "(scope = 'plant' AND battery_id IS NULL) OR (scope = 'card' AND battery_id IS NOT NULL)",
            name="ck_part_rules_scope",
        ),
        CheckConstraint(
            "match_kind IN ('name', 'appearance', 'node')", name="ck_part_rules_match_kind"
        ),
        # The CAD look is no evidence across batteries: only a card's rule
        # may match by appearance or by one node.
        CheckConstraint(
            "match_kind = 'name' OR scope = 'card'", name="ck_part_rules_card_only_kinds"
        ),
        CheckConstraint("btrim(match_key) <> ''", name="ck_part_rules_match_key"),
        CheckConstraint(
            "(match_kind = 'node') = (media_sha IS NOT NULL) "
            "AND (media_sha IS NULL OR media_sha ~ '^[0-9a-f]{64}$')",
            name="ck_part_rules_media_sha",
        ),
        CheckConstraint(
            f"layer_code IS NULL OR layer_code IN ({LAYER_CODES_SQL})",
            name="ck_part_rules_layer_code",
        ),
        CheckConstraint(
            "name_uk IS NULL OR char_length(btrim(name_uk)) BETWEEN 1 AND 60",
            name="ck_part_rules_name_uk",
        ),
        CheckConstraint("state IN ('draft', 'live')", name="ck_part_rules_state"),
        CheckConstraint(
            "(retired_at IS NULL) = (retired_by_name IS NULL)", name="ck_part_rules_retired"
        ),
        # One draft and one live rule per key, among the rules not retired.
        # NULLS NOT DISTINCT, or every plant rule (battery_id NULL) would be
        # distinct from every other and the plant could hold two live rules
        # for one CAD name.
        Index(
            "uq_part_rules_key",
            "scope",
            "battery_id",
            "match_kind",
            "match_key",
            "state",
            unique=True,
            postgresql_where=sa_text("retired_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
    )


class LayerLabel(Base):
    """What each of the nine layers is called on every screen and every table.

    Plant-wide (concept §5 ★): one switch must not read differently on two
    tables. Seeded by the migration with the labels of `LAYERS`.
    """

    __tablename__ = "layer_labels"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    label_uk: Mapped[str] = mapped_column(String, nullable=False)
    # NULL on the nine rows the migration seeded: nobody typed them.
    updated_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(f"code IN ({LAYER_CODES_SQL})", name="ck_layer_labels_code"),
        CheckConstraint(
            "char_length(btrim(label_uk)) BETWEEN 1 AND 40", name="ck_layer_labels_label"
        ),
    )


class CatalogStageView(Base):
    """One stage's view of one battery's model: each layer shown, ghosted or hidden.

    Sparse («Р-25g-c»): `layers` keeps only the layers that differ from the
    defaults in `core.stage_views`, so saving the default view stores `{}`
    and a default changed in code reaches every layer a card did not
    override. Written by `PUT …/model3d/stage-views/{stage}`
    (`catalog_tuning_service.put_stage_view`); every stamp of the card's model
    writes the EFFECTIVE views of all four stages into the file's root
    `extras.stage_views`.
    """

    __tablename__ = "catalog_stage_views"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_catalog_stage_views_battery", ondelete="CASCADE"),
        nullable=False,
    )
    stage: Mapped[str] = mapped_column(String(10), nullable=False)
    layers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "stage IN ('assembly', 'welding', 'soldering', 'testing')",
            name="ck_catalog_stage_views_stage",
        ),
        CheckConstraint(
            "jsonb_typeof(layers) = 'object' AND NOT jsonb_path_exists(layers, "
            "'$.keyvalue() ? (!(@.key like_regex \"^(cells|weld_strip|balancer|holder|"
            'power|insulation|solder|shell|other)$") '
            '|| !(@.value == "shown" || @.value == "ghost" || @.value == "hidden"))\')',
            name="ck_catalog_stage_views_layers",
        ),
        UniqueConstraint("battery_id", "stage", name="uq_catalog_stage_views_battery_stage"),
    )


class WorkerSession(Base):
    """One signed-in device, so that signing out of one is possible at all.

    Until 26.08.2026 the only revocation the system had was
    `workers.token_version`: bumping it kills every cookie the person holds,
    everywhere, at once. That is the right answer for a demotion and the wrong
    one for «я заходив з чужого телефона» — the foreman who wants that phone
    out has to sign himself out of the tablet and the panel too.

    So the cookie now carries a `sid`, and this table is what that id points
    at. A row is written by every login path; `get_current_user` refuses a
    token whose row is missing or revoked, and stamps `last_seen_at` so the
    list can say which device is the one being read on right now.

    **A token without a `sid` is still honoured.** Every cookie in the plant on
    deploy day was minted before this column existed, and a deploy that signs
    the whole shift out at 06:00 is not a security improvement. Those cookies
    are governed by `token_version` exactly as before and simply do not appear
    in anybody's device list; they age out within the week.
    """

    __tablename__ = "worker_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False
    )
    # The `sid` claim. Random, not derived from anything about the person: it
    # travels in a cookie that crosses the plant network in clear text, so it
    # must say nothing on its own.
    jti: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)

    # What the person reads in the list -- «Chrome на Windows» and the like.
    # Computed once at login from the User-Agent and stored, rather
    # than re-derived on every read: the string is what somebody recognises
    # their own device by, and it must not change under them because the
    # parser was improved.
    device_label: Mapped[str] = mapped_column(String(80), nullable=False)
    # The raw header behind that label, truncated. Kept because the label is a
    # guess and this is the evidence -- when somebody says «це не я», the
    # answer is in here and not in a prettified summary.
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # IPv6 needs 45 characters. NULL when the proxy sent nothing usable.
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Stamped by `get_current_user`, but not on every request -- see
    # SEEN_THROTTLE in core/sessions.py. A write per request on the hot path
    # would cost more than the field is worth.
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # When the cookie itself dies. Rows past it are dead weight and the nightly
    # job deletes them; keeping the column means that clean-up never has to
    # guess a lifetime from the role, which is editable data.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Set, never deleted: the row is the record that a device WAS signed in,
    # and a list of what was ended and when is the point of having it.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Who ended it, in words the person can read: «Ви», «Керівник Петренко»,
    # «Автоматично (зміна ролі)». NULL while the session is live.
    revoked_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The table this device was opened at, when a table PIN or a badge opened
    # it («Т-1», a8d3f1c6e529); NULL for a phone or a desk. A station's screen
    # is shared, so a session opened there never shows money: the pay reads
    # refuse it (`refuse_table_session`). It also names the seat whose end
    # revokes the session, which until now was read off `device_label`.
    station_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # «СК-24» (f6a2c9e4b718): when a fresh code from a table's screen last
    # proved this device at a live station socket, and which table showed it
    # (NULL for the wall kiosk). Worker phones are off the plant LAN since
    # P-10/P-11, so this -- not the network -- is what the routes that act on
    # the floor ask for, within the current station day
    # (`core.security.require_floor_proof`). A PIN or a badge at a kiosk
    # proves its table session the same way.
    proved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proved_station_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # «СК-25»: the position the phone reported with its last claim of a code
    # -- a recorded signal, never a gate (`core/geo_signal.py`).
    # `geo_state` is `ok` with a point, or why there is none.
    geo_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    geo_lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    geo_accuracy_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    geo_state: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # «СК-30»: the known phone this session was opened from. NULL for a session
    # no phone cookie stands behind -- a management login, a table PIN or badge,
    # a cookie from before the table. Forgetting a device ends exactly the rows
    # that name it; the 2 h belt on the contacts and the PIN reads it too.
    device_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("worker_devices.id", ondelete="SET NULL"), nullable=True
    )

    worker = relationship("Worker")

    __table_args__ = (
        CheckConstraint(
            "proved_station_code IS NULL OR proved_at IS NOT NULL",
            name="ck_worker_sessions_proved",
        ),
        CheckConstraint(
            "geo_state IS NULL OR geo_state IN ('ok', 'denied', 'unavailable', 'timeout')",
            name="ck_worker_sessions_geo_state",
        ),
        CheckConstraint(
            "(geo_state IS NOT DISTINCT FROM 'ok') = (geo_lat IS NOT NULL AND geo_lon IS NOT NULL) "
            "AND (geo_lat IS NULL OR geo_lat BETWEEN -90 AND 90) "
            "AND (geo_lon IS NULL OR geo_lon BETWEEN -180 AND 180) "
            "AND (geo_accuracy_m IS NULL OR geo_accuracy_m >= 0)",
            name="ck_worker_sessions_geo_point",
        ),
        # Every read is "this person's sessions, newest first".
        Index("ix_worker_sessions_worker_id", "worker_id", "last_seen_at"),
        # And every authenticated request is a lookup by the claim.
        Index("ix_worker_sessions_jti", "jti"),
        Index(
            "ix_worker_sessions_device_id",
            "device_id",
            postgresql_where=sa_text("device_id IS NOT NULL"),
        ),
    )


class HomeSession(Base):
    """One device signed in through the read-only door from home («СК-45», P-125 D1).

    A table of its own, never a flag on `worker_sessions`: the row has nowhere
    to say «at a table» -- no `proved_at`, no `station_code`, no `device_id` --
    so a home session cannot be mistaken for a floor one by any reader of that
    table. It lives 90 days fixed from its birth (P-151 A1) and is never
    renewed by use; at most three live per person, the oldest ends.
    `core/home_session.py` writes and reads it.
    """

    __tablename__ = "home_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", ondelete="CASCADE", name="fk_home_sessions_worker_id"),
        nullable=False,
    )
    # The `sid` claim of the `home_code` cookie. Random, unique.
    jti: Mapped[str] = mapped_column(String(32), nullable=False)
    device_label: Mapped[str] = mapped_column(String(80), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="ck_home_sessions_expires_after_birth"),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_reason IS NOT NULL",
            name="ck_home_sessions_revoked_reason",
        ),
        UniqueConstraint("jti", name="uq_home_sessions_jti"),
        Index("ix_home_sessions_worker_id", "worker_id", "created_at"),
    )


class AuthSettings(Base):
    """The plant's switches for the doors people sign in by, in one row («СК-45», P-125 D4).

    `home_login_enabled` is «Вхід з дому для працівників» on «Система»: off
    after the deploy, and the owner turns it on. Off closes the door at the
    next request of every home session; the passwords stay, so switching back
    on asks nobody to start over. A single row (`id = 1`), the `kiosk_settings`
    pattern.
    """

    __tablename__ = "auth_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    home_login_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (CheckConstraint("id = 1", name="ck_auth_settings_singleton"),)


class WorkerDevice(Base):
    """A phone a worker signs in from («СК-30», P-58, M2-21 F1).

    After «СК-24» a worker's identity rested on a phone number and a live code,
    and the code proves a screen, not a person. This row is the person half:
    the phone holds a long-lived random cookie (`worker_device`), and a login
    from a phone the person has no trusted row for opens no session until
    somebody who can vouch says yes (`services/worker_devices.py`).

    One row per person per phone: `token_hash` is the sha256 of
    `<worker_id>:<cookie>`, so a phone lent to a colleague keeps its one cookie
    and its owner's trust. Unique among live rows only: a forgotten or refused
    phone that asks again gets a new row, and the old one stays as the record
    of what happened to it.
    """

    __tablename__ = "worker_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # The same crude read as `worker_sessions.device_label`, computed once.
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    # Where the phone last signed in from, as a person reads it: the table and
    # what the position said («СК-25»). A pending phone has no session to read
    # this from, and the people asked to vouch for it need it.
    place: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # NULL on a phone still waiting for an answer.
    trusted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # `first`, `telegram`, `device` or `chief:<id>`: who vouched for it.
    trusted_by: Mapped[str | None] = mapped_column(String(24), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Named, because `workers.tg_bound_device_id` is a second way between the tables.
    worker = relationship("Worker", foreign_keys="WorkerDevice.worker_id")

    __table_args__ = (
        CheckConstraint(
            "(trusted_at IS NULL) = (trusted_by IS NULL)",
            name="ck_worker_devices_trusted_pair",
        ),
        CheckConstraint(
            "trusted_by IS NULL OR trusted_by ~ '^(first|telegram|device|chief:[0-9]+)$'",
            name="ck_worker_devices_trusted_by",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="ck_worker_devices_revoked_pair",
        ),
        Index(
            "uq_worker_devices_token_hash",
            "token_hash",
            unique=True,
            postgresql_where=sa_text("revoked_at IS NULL"),
        ),
        # Trust on first use is one phone: two logins racing on a person's
        # morning cannot both be it, and the loser is an ordinary new phone.
        Index(
            "uq_worker_devices_one_first",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("trusted_by = 'first' AND revoked_at IS NULL"),
        ),
        Index("ix_worker_devices_worker_id", "worker_id", "revoked_at"),
        # The chief's «Нові телефони» reads the plant's waiting rows on every poll.
        Index(
            "ix_worker_devices_pending",
            "last_seen_at",
            postgresql_where=sa_text("trusted_at IS NULL AND revoked_at IS NULL"),
        ),
    )


class WorkerBadge(Base):
    """A person's badge: the QR that seats them at a table and opens their cabinet («Т-1»).

    The code on the sticker exists on paper and here as a sha256, nowhere
    else (`core/badges.py`). One badge is in force per person -- the partial
    unique below -- and a new one revokes the old in the same transaction, so a
    lost badge is dead the moment its replacement prints. A row is never
    deleted: a revoked badge is the record that one was issued, to whom, by
    whom and when it stopped working.
    """

    __tablename__ = "worker_badges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # A copy of the name, not a foreign key: the person who issued it may be
    # archived long before the badge is.
    issued_by_name: Mapped[str] = mapped_column(
        String(120), nullable=False, server_default=sa_text("''")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # `reissued` -- a new badge printed; `lost` -- switched off without a new
    # one; `archived` -- the person left.
    revoked_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "revoked_reason IS NULL OR revoked_reason IN ('lost', 'reissued', 'archived')",
            name="ck_worker_badges_revoked_reason",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name="ck_worker_badges_revoked_pair",
        ),
        UniqueConstraint("token_hash", name="uq_worker_badges_token_hash"),
        Index(
            "uq_worker_badges_open",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("revoked_at IS NULL"),
        ),
    )


class StationTablet(Base):
    """A tablet that runs a station page, as its own heartbeat reports it («Т-2b»).

    Batch «Т» (designed 27.09.2026): the table's screen is a tablet in a locked
    box. The station page posts a beat every minute -- the id it knows itself
    by, the table, the model, the charge, whether it charges, the browser --
    and the beat is an upsert on `device_id`, so one row is one tablet for as
    long as it lives, whichever table it is moved to.

    `device_id` is Fully Kiosk's own id when the page runs in Fully, else one
    the page made and keeps in its storage -- a cleared browser is a new row,
    and the old one reads «не на зв'язку» until somebody forgets it.
    `unplugged_since` is set by the first beat that says «not charging» and
    cleared by the first that says «charging»: the panel names a tablet
    «не заряджається» once a second beat has confirmed it, so a cable that is
    reseated says nothing. `offline_notified_at` makes «не на зв'язку» one
    message per silence, as `print_agents` has it.

    A tablet does not report its scanner: a wedge over OTG is a keyboard to
    the page and invisible to it. A table whose scans stop is «Р-18»'s idle
    notice, not this row's. So the scanner is typed by a person on «Пристрої»
    (`scanner_label`, «СК-4», 05.10.2026) -- the register of which scanner
    hangs on which tablet.

    `battery_min_today` and `beats_missed_today` are the pilot's two numbers
    kept in the row («СК-3» keeps them in Redis for a day; these outlive a
    Redis restart): the lowest charge any beat reported today and the minutes
    without a beat between today's beats. Both belong to the Kyiv day of
    `last_seen_at` -- the first beat of a new day starts them again.
    """

    __tablename__ = "station_tablets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_station_tablets_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    model: Mapped[str] = mapped_column(String(80), nullable=False, server_default=sa_text("''"))
    # The name people give the tablet on «Пристрої»; empty shows the model.
    label_uk: Mapped[str] = mapped_column(String(80), nullable=False, server_default=sa_text("''"))
    # The browser the page runs in: «Fully 1.56» or «браузер».
    app: Mapped[str] = mapped_column(String(40), nullable=False, server_default=sa_text("''"))
    battery: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    plugged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    unplugged_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    offline_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # «XB-D30 № 3»: which scanner hangs on this tablet, typed on «Пристрої».
    scanner_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    battery_min_today: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    beats_missed_today: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # «Т-13a»: what the last beat said about the screen; NULL when the page
    # cannot tell (a bare browser). `dark_beat_at` is the first beat on which
    # a page under Fully said `dark_proven` -- three beats in a row in the dark
    # (P-143a) -- and only then is its screen turned on from the site.
    screen_on: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    dark_beat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("device_id", name="uq_station_tablets_device"),
        CheckConstraint(
            "battery IS NULL OR battery BETWEEN 0 AND 100", name="ck_station_tablets_battery"
        ),
        CheckConstraint(
            "unplugged_since IS NULL OR plugged IS FALSE",
            name="ck_station_tablets_unplugged_pair",
        ),
        CheckConstraint(
            "battery_min_today IS NULL OR battery_min_today BETWEEN 0 AND 100",
            name="ck_station_tablets_battery_min",
        ),
        CheckConstraint(
            "beats_missed_today IS NULL OR beats_missed_today >= 0",
            name="ck_station_tablets_beats_missed",
        ),
    )


class StationContactDay(Base):
    """One station device's contact with the server on one Kyiv day at one table («ЗС-1a», P-250).

    The exposure behind every number about lost connections: only a device with
    a row was on contact that day, so a table without one never reads as one
    «без обривів». Written by `contact_losses.record` after each beat's own
    commit, whichever of the three beats it was; upserted every minute, so there
    is no serial id. `workplace_code` is '' for a tablet at no table. The device and
    the table are kept as text and there is no key to `station_tablets`:
    «Забути планшет» deletes the tablet's row and its days stay. Kept forever.

    `last_addr` is the address a PC's beats came from: a silent page has no
    other tie to its row on «Пристрої» (`print_agents.address`). NULL for a tablet.

    `boot_id` / `boots` are the page's load and how many there were; no beat
    carries one until «ЗС-1b», which also fills `reports_losses` (the bundle
    keeps its own record of losses) and `records_dropped`. The three `rssi_*`
    are the day's Wi-Fi signal, written from «Т-17b» of P-234 on.
    """

    __tablename__ = "station_contact_days"

    device_id: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    workplace_code: Mapped[str] = mapped_column(
        Text, primary_key=True, server_default=sa_text("''")
    )
    device_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_station_contact_days_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    beats: Mapped[int] = mapped_column(Integer, nullable=False)
    first_beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_beat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_addr: Mapped[str | None] = mapped_column(String(45), nullable=True)
    boot_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    boots: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    reports_losses: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    records_dropped: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("0")
    )
    rssi_min: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    rssi_sum: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rssi_n: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        CheckConstraint("device_kind IN ('tablet', 'pc')", name="ck_station_contact_days_kind"),
        CheckConstraint("beats >= 1", name="ck_station_contact_days_beats"),
        CheckConstraint("last_beat_at >= first_beat_at", name="ck_station_contact_days_order"),
        CheckConstraint(
            "boots >= 0 AND records_dropped >= 0", name="ck_station_contact_days_counts"
        ),
        CheckConstraint(
            "rssi_min IS NULL OR rssi_min BETWEEN -120 AND 0", name="ck_station_contact_days_rssi"
        ),
        Index("ix_station_contact_days_day", "day"),
    )


class BackendStart(Base):
    """One start of the backend («ЗС-1a»): what tells a lost network from a deploy, for good."""

    __tablename__ = "backend_starts"

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    version: Mapped[str] = mapped_column(Text, nullable=False)


class StationContactLoss(Base):
    """One stretch a station device was without the server («ЗС-1a», P-250).

    `source` says who saw it. The server writes a row when a beat comes more
    than 150 s after the device's previous one: it cannot tell a dead network
    from a tablet switched off, so its cause is 'dark' (the tablets' screen plan
    kept it dark all that time) or 'unknown'; 'restart' waits for «ЗС-1b», whose
    beats say when a page has just loaded. The page's own records join there
    too, under a `client_id` it makes, with the three causes only a running page
    can know. The CHECKs hold the two apart. No person is here.

    The device and the table are text, as in `StationContactDay`, so the row
    outlives both; the table is the one the stretch BEGAN at. The charge,
    «на зарядці» and the screen at the two ends are a tablet's; `ap_*`, the
    access point at the two ends, wait for «ЗС-3». Kept forever.
    """

    __tablename__ = "station_contact_losses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    device_id: Mapped[str] = mapped_column(Text, nullable=False)
    device_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workplaces.id", name="fk_station_contact_losses_workplace", ondelete="SET NULL"
        ),
        nullable=True,
    )
    workplace_code: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cause: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    gateway_answered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    backend_started_inside: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    spans_reload: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    battery_before: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    battery_after: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    plugged_before: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    plugged_after: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    screen_before: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    screen_after: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ap_before: Mapped[str | None] = mapped_column(String(17), nullable=True)
    ap_after: Mapped[str | None] = mapped_column(String(17), nullable=True)

    __table_args__ = (
        UniqueConstraint("client_id", name="uq_station_contact_losses_client"),
        CheckConstraint("device_kind IN ('tablet', 'pc')", name="ck_station_contact_losses_kind"),
        CheckConstraint("workplace_code <> ''", name="ck_station_contact_losses_table"),
        CheckConstraint("ended_at >= started_at", name="ck_station_contact_losses_order"),
        CheckConstraint(
            "cause IN ('network', 'server', 'stall', 'restart', 'dark', 'unknown')",
            name="ck_station_contact_losses_cause",
        ),
        CheckConstraint("source IN ('page', 'server')", name="ck_station_contact_losses_source"),
        CheckConstraint(
            "(source = 'page') = (cause IN ('network', 'server', 'stall'))",
            name="ck_station_contact_losses_cause_source",
        ),
        CheckConstraint(
            "(client_id IS NOT NULL) = (source = 'page')",
            name="ck_station_contact_losses_client_iff_page",
        ),
        CheckConstraint(
            "(battery_before IS NULL OR battery_before BETWEEN 0 AND 100) "
            "AND (battery_after IS NULL OR battery_after BETWEEN 0 AND 100)",
            name="ck_station_contact_losses_battery",
        ),
        CheckConstraint(
            "(ap_before IS NULL OR ap_before ~ '^[0-9a-f]{2}(:[0-9a-f]{2}){5}$') "
            "AND (ap_after IS NULL OR ap_after ~ '^[0-9a-f]{2}(:[0-9a-f]{2}){5}$')",
            name="ck_station_contact_losses_ap",
        ),
        # Two beats that judge the same silence write one row.
        Index(
            "uq_station_contact_losses_server",
            "device_id",
            "started_at",
            unique=True,
            postgresql_where=sa_text("source = 'server'"),
        ),
        Index("ix_station_contact_losses_table_started", "workplace_code", "started_at"),
        Index("ix_station_contact_losses_started", "started_at"),
    )


# 🔥 ENTITY 5: administrative action log (audit)
class AdminActionLog(Base):
    __tablename__ = "admin_action_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    admin_name: Mapped[str] = mapped_column(String, nullable=False)  # Who made the change
    action_type: Mapped[str] = mapped_column(String, nullable=False)  # "Edit", "Delete"
    description: Mapped[str] = mapped_column(String, nullable=False)  # What exactly was changed
    timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Computed by the database, never written by anything here: forty-six
    # places create a journal row and two migrations write them in raw SQL, so
    # a column a writer must remember to set is a column that will be wrong on
    # the one row somebody needs. Which action types are cosmetic, and why
    # «Ролі» and «Доступ» are not, is in core/journal_policy.py; the expression
    # itself is frozen into the schema by b2e7f4a9c135.
    keep_forever: Mapped[bool] = mapped_column(
        Boolean,
        Computed(KEEP_FOREVER_SQL, persisted=True),
        nullable=False,
    )
    # «Ж-15c»: the one person the line is about, where it is about one. A
    # person's own act (a sign-in, their own profile) is about that person. It
    # is what keeps a hidden person's lines from a reader below the stealth
    # gate; NULL on every line written before the column, which that rule finds
    # by the full name in the words. SET NULL: the line outlives the card.
    subject_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_admin_action_logs_subject_worker", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        # The log is always read as ORDER BY timestamp DESC LIMIT n.
        Index("ix_admin_action_logs_timestamp", "timestamp"),
        # And the monthly pass reads it the other way round: the oldest of the
        # rows that may go. Partial, because the rows that may not go are the
        # majority and have no business in this index.
        Index(
            "ix_admin_action_logs_purgeable",
            "timestamp",
            postgresql_where=sa_text("NOT keep_forever"),
        ),
    )


class DayExport(Base):
    """
    One row per file pair the daily export has put on Google Drive.

    Until this table the links went out in a single Telegram message and were
    kept nowhere, so nothing could answer "what has already been shipped for
    this date" -- which is exactly what a correction needs to know. Two things
    depend on it: the revision number that names the new file, and the file id
    that lets us rename the superseded one.

    `drive_file_id` is nullable because the backfill row for dates exported
    before this table existed has no id to record; that row still holds the
    revision number, and renaming is simply skipped for it.
    """

    __tablename__ = "day_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # 1 is the ordinary evening export; 2 and up are corrections.
    revision: Mapped[int] = mapped_column(Integer, nullable=False)

    file_name: Mapped[str | None] = mapped_column(String, nullable=True)
    drive_link: Mapped[str | None] = mapped_column(String, nullable=True)
    drive_file_id: Mapped[str | None] = mapped_column(String, nullable=True)

    worklog_file_name: Mapped[str | None] = mapped_column(String, nullable=True)
    worklog_link: Mapped[str | None] = mapped_column(String, nullable=True)
    worklog_file_id: Mapped[str | None] = mapped_column(String, nullable=True)

    # «Р-23»: the person who pressed «Фінальне зведення дня», copied at the
    # press. NULL is the scheduler -- the 17:40 job and the hourly catch-up --
    # and every row written before 25.09.2026, which nobody can tell apart.
    triggered_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # The revision number is computed as MAX(revision) + 1 for the date and
        # then written back. Two exporters racing on one date -- the 17:40 job
        # and the hourly catch-up have raced before -- would otherwise both
        # claim the same number and put two files with one name on Drive.
        UniqueConstraint("work_date", "revision", name="uq_day_exports_date_revision"),
        CheckConstraint("revision >= 1", name="ck_day_exports_revision_positive"),
    )


# 🔥 ENTITY 15: the printers themselves, described rather than hardcoded
class SalaryReportRun(Base):
    """What the payroll workbook was priced with, each time one was made.

    The sheet is generated from three things that are not in it: the two hourly
    rates, typed into a modal, and the set of posts flagged «Висока ставка» in
    the dictionary at that moment. None of the three was recorded anywhere, so
    flipping the flag on a post today changed what last month's payroll printed,
    and two copies of the same period could differ with nothing to say why
    (audit 26.08.2026, H-2).

    The rates are worse than merely untracked: they live in the director's own
    browser (`usePersistentState('director_rate_high')`), so the same period run
    from two machines is two different sheets, both of them plausible.

    This table does not reproduce a report — the attendance it reads is still in
    `attendances`, and re-running the same period with the same three inputs
    gives the same numbers back. What it records is the inputs, so that the
    question «what were we paying in July» has an answer that is not somebody's
    memory of a modal.
    """

    __tablename__ = "salary_report_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    # SET NULL, and the name stored beside it: the person who ran the payroll in
    # March may be gone by the audit in December, and «хто це робив» must still
    # have an answer then.
    generated_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    generated_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # «Ж-6» (`b3e8d1f4a627`): what the run was — the plant's workbook or one
    # person's sheet. The run list in «Оплати» reads 'workbook' only; never
    # `worker_id IS NULL`, which a deleted person's sheets also are.
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="workbook", default="workbook"
    )

    # «Ж-6»: the person a per-person pay sheet was made for, NULL on a
    # workbook run. SET NULL for the reason `generated_by_id` gives above.
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_salary_report_runs_worker_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Numeric, like every other money column here: these two multiply into
    # wages, and a float that arrived as 150.10 does not stay 150.10. NULL on a
    # run made since «Щ»: the rates are a list, and `pricing_note` says what
    # the sheet was priced with in the words its stamp prints.
    rate_high: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    rate_low: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    pricing_note: Mapped[str | None] = mapped_column(String, nullable=True)

    # The high-rate set as the dictionary held it, codes joined by ", " in sort
    # order. A text column rather than JSON because the question it answers is
    # read by a person — «які посади тоді були на високій ставці» — and because
    # this schema has no JSON column anywhere else to be consistent with.
    high_rate_codes: Mapped[str] = mapped_column(String, nullable=False, server_default="")

    # The sheet's own totals, so that two runs can be compared without
    # regenerating either of them.
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    total_hours: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    total_salary: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        CheckConstraint("kind IN ('workbook', 'person')", name="ck_salary_report_runs_kind"),
    )


class Printer(Base):
    """One Godex on the shop floor.

    There were two, their USB serials were two module-level constants, and
    choosing between them was a pair of positional arguments in an if/else. A
    third printer does not fit that shape -- and neither does the owner's
    «выбирать принтер» of 19.08.2026, which is a request to change the assignment
    without a deploy.

    Geometry lives here because it is the owner's business: a roll is bought,
    measured in GoLabel2 and typed in. `^W`, `^Q`, `^H` and `^S` are built from
    these columns for every label kind, so one roll change is one edit rather
    than a grep through the command builders.

    `usb_serial` is how a printer is FOUND (`/sys/class/usbmisc/lp*/device/serial`);
    `device_fallback` is where to write when the probe finds nothing -- the udev
    symlink on the factory server, or the literal «MOCK», which is also the
    switch that makes printing an emulation off-hardware. The migration seeds it
    from the PRINTER_DEVICE / PRINTER_BATTERIES the container already carries, so
    deploy day changes nothing; from then on this column is the only source.
    """

    __tablename__ = "printers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String, index=True, nullable=False)
    label_uk: Mapped[str] = mapped_column(String, nullable=False)

    usb_serial: Mapped[str] = mapped_column(String, nullable=False)
    device_fallback: Mapped[str] = mapped_column(
        String, nullable=False, server_default=sa_text("'MOCK'")
    )

    width_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    height_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    gap_mm: Mapped[int] = mapped_column(Integer, nullable=False)
    darkness: Mapped[int] = mapped_column(Integer, nullable=False)
    speed: Mapped[int] = mapped_column(Integer, nullable=False)

    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )

    # A picture goes out as EZPL's `Q` (services/label_render.py; only the
    # diagnostic test print and the bitmap unit QR draw one), and nothing in
    # the GoDEX manual says whether a set bit in a row means black or white. Nobody can settle that from a development machine, so it is a
    # checkbox on the card: a first test print that comes out as a solid
    # rectangle costs one label rather than a release.
    graphic_invert: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )

    # How this machine's stickers are made («НЛ-1a», 25.11.2026). `text` is
    # what the plant has always printed: resident-font `A` commands laid out by
    # a fixed character cell. `picture` is the server drawing the whole sticker
    # (services/label_draw.py) and sending one `Q` picture — even margins and
    # aligned columns, at the cost of a per-printer proof. A switch per printer,
    # because it is the rollout and the rollback: nothing changes on a machine
    # until somebody turns it on «Принтери та формати».
    print_mode: Mapped[str] = mapped_column(
        String(8), default="text", nullable=False, server_default=sa_text("'text'")
    )

    # How the bytes reach the machine. `usb` is every printer this repository
    # has ever had: the backend opens a device node on the factory server and
    # writes to it. `agent` is a printer standing on a station PC, whose bytes
    # leave through the long-poll that PC dials -- the owner, 17.09.2026, on the
    # alternative of a USB cable across the shop to the server: «Подключается в USB сервера ЭТО УЖАСТНАЯ ИДЕЯ».
    # `usb_serial` and `device_fallback` keep their meaning for `usb` and are
    # ignored for `agent`: the device is chosen by the station's own PC, and
    # this server has never seen that node.
    transport: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=sa_text("'usb'")
    )

    # «Т-3» (03.10.2026): `tcp` is a printer on the network that takes its bytes
    # on port 9100 straight from this server -- the printer at a tablet's table,
    # because Android's web view has no WebUSB and a tablet cannot drive a USB
    # Godex. `address` is its IPv4 address and belongs to `tcp` alone
    # (`ck_printers_tcp_address`); which addresses a card may carry -- the
    # plant's LAN only -- is decided on the card, because the ranges are a
    # setting and a CHECK cannot read one.
    address: Mapped[str | None] = mapped_column(String(45), nullable=True)

    # What the machine last said about itself, and when it said it. The bench of
    # 18.09.2026 read `~S,CHECK` over usblp on the plant's own Godex: `00` ready,
    # `04` for a head cover open AND for a roll pulled -- one code for both, so
    # one sentence names both repairs -- `01` once after a reload and a FEED.
    # Stored as one literal and never as a set of flags, because a person repairs
    # one thing at a time and the card has to say which one.
    #
    # NULL is «never read», which is not the same fact as `unknown` («asked, no
    # answer»): a printer nobody has polled yet must not look broken. The two
    # columns move together -- a state with no timestamp is a claim about now
    # that nobody can check -- and `ck_printers_condition_pair` enforces it.
    #
    # The rule this column serves: a state may refuse a job BEFORE any byte is
    # written; it may never resolve one that was. `label_runs.printed` comes from
    # the agent's own completed write, never from here.
    last_condition: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_condition_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # The station PC this printer hangs on («С-2», 27.09.2026). Until then the
    # link ran the other way -- one agent row per printer -- and a PC with two
    # Godex, or a PC enrolled before its printer was plugged in, had no shape.
    # RESTRICT: a PC is forgotten only after its printers are detached, and
    # the sentence in CONSTRAINT_MESSAGES says so. NULL for every `usb` machine
    # (`ck_printers_agent_transport`), and for a station card whose PC is gone.
    agent_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("print_agents.id", name="fk_printers_agent", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    __table_args__ = (
        # Named, because label_kinds.printer_code points at it and because a
        # duplicate has to reach CONSTRAINT_MESSAGES as Ukrainian, not a 500.
        UniqueConstraint("code", name="uq_printers_code"),
        # The bounds are the printer's, not a guess: ^W and ^Q are millimetres
        # on a 4-inch head, ^H is 0..20 and ^S is 1..10 in the EZPL manual. A
        # value outside them is not a wrong label, it is a printer that stops
        # answering until somebody power-cycles it.
        CheckConstraint("width_mm BETWEEN 1 AND 110", name="ck_printers_width"),
        CheckConstraint("height_mm BETWEEN 1 AND 300", name="ck_printers_height"),
        CheckConstraint("gap_mm BETWEEN 0 AND 20", name="ck_printers_gap"),
        CheckConstraint("darkness BETWEEN 0 AND 20", name="ck_printers_darkness"),
        CheckConstraint("speed BETWEEN 1 AND 10", name="ck_printers_speed"),
        CheckConstraint("transport IN ('usb', 'agent', 'tcp')", name="ck_printers_transport"),
        CheckConstraint(
            "(transport = 'tcp') = (address IS NOT NULL)", name="ck_printers_tcp_address"
        ),
        Index("uq_printers_address", "address", unique=True),
        CheckConstraint(
            "agent_id IS NULL OR transport = 'agent'", name="ck_printers_agent_transport"
        ),
        CheckConstraint(
            "last_condition IS NULL OR last_condition IN ('ready', 'attention', 'busy', 'unknown')",
            name="ck_printers_last_condition",
        ),
        CheckConstraint(
            "(last_condition IS NULL) = (last_condition_at IS NULL)",
            name="ck_printers_condition_pair",
        ),
        CheckConstraint("print_mode IN ('text', 'picture')", name="ck_printers_print_mode"),
    )


# 🔥 ENTITY 16: what kind of label goes to which printer
class LabelKind(Base):
    """The assignment «this kind of sticker prints on that machine».

    A separate table rather than a column on `printers` because the mapping is
    many-to-one and moves: the extended battery label and the box label share
    the third printer today, and the owner may split them across two rolls
    tomorrow without anybody rebuilding an image.

    `printer_code` is RESTRICT for the same reason `workers.system_role` is:
    deleting the machine a label kind still points at would leave the queue
    with nowhere to send it, and it would be discovered at the printer.
    """

    __tablename__ = "label_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String, index=True, nullable=False)
    label_uk: Mapped[str] = mapped_column(String, nullable=False)
    printer_code: Mapped[str] = mapped_column(
        String,
        ForeignKey("printers.code", ondelete="RESTRICT", name="fk_label_kinds_printer_code"),
        nullable=False,
    )
    # The order the print screen lists them in -- the same idea as
    # specializations.position, so the foreman's cards do not shuffle.
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    # «НЛ-1b» (05.12.2026): the kind's own switch «Малюнком». On a printer set to
    # `picture` the sticker is drawn by the server only when this is on too and
    # no saved layout is active for the kind (`printer_service.drawn_kind`).
    # False by default, so a printer turned to `picture` changes only the kinds
    # somebody switched; `battery_spec` starts true, as it printed before.
    drawn: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default=sa_text("false")
    )

    printer: Mapped["Printer"] = relationship("Printer")

    __table_args__ = (UniqueConstraint("code", name="uq_label_kinds_code"),)


class LabelLayout(Base):
    """One saved version of a label's layout, for one kind on one roll («П-9», 10.10.2026).

    The owner, 19.09.2026: the fields of a sticker switched on and dragged into
    place with the mouse, printed exactly as shown, every change kept with a way
    back. `items` is a template, never the label itself: `{kind, field, x, y,
    ...}` per element, where `field` names what fills it -- the serial, the
    date, the article, a free line -- because a unit label's serial changes on
    every pack and a list of literal strings could not be what is stored.

    Keyed by kind AND roll: a layout drawn for 58 x 40 must not follow the kind
    onto a 30 x 20 roll when somebody repoints it, and one layout serves every
    station printer that holds the same roll.

    Append-only. A save INSERTs the next version and moves `is_active` to it;
    «Повернути цю версію» INSERTs a copy as the newest. Nothing UPDATEs `items`
    and nothing deletes a row, so the history is the table read top to bottom.
    The partial unique index is what keeps one printing version per key -- the
    database, not the service. No rows are seeded: until the first save the
    code's own builders print, byte for byte as before
    (`services/label_layouts.py`).
    """

    __tablename__ = "label_layouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    roll_w_mm: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    roll_h_mm: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )
    note: Mapped[str] = mapped_column(
        String(200), default="", server_default=sa_text("''"), nullable=False
    )
    # A copied name, like every actor column: the version keeps saying who
    # drew it after the account is gone.
    created_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "label_kind", "roll_w_mm", "roll_h_mm", "version", name="uq_label_layouts_version"
        ),
        CheckConstraint("label_kind ~ '^[a-z][a-z0-9_]{0,31}$'", name="ck_label_layouts_kind"),
        CheckConstraint("roll_w_mm > 0 AND roll_h_mm > 0", name="ck_label_layouts_roll"),
        CheckConstraint("version >= 1", name="ck_label_layouts_version"),
        CheckConstraint("jsonb_typeof(items) = 'array'", name="ck_label_layouts_items"),
        Index(
            "uq_label_layouts_active",
            "label_kind",
            "roll_w_mm",
            "roll_h_mm",
            unique=True,
            postgresql_where=sa_text("is_active"),
        ),
    )


# 🔥 ENTITY 17: the station PC that owns a printer of its own
class PrintAgent(Base):
    """The station PC, and the key it dials the server with.

    Batch «М». Until now every printer was a device node on the factory server
    and the whole queue was one in-process pipeline. A printer that stands at
    an assembly table is on that table's PC, and the server reaches it the only
    way a server should reach a machine on the floor: it does not. The station
    dials out, holds a long-poll open, and is handed the bytes to write.

    **Since «С-2» (27.09.2026) the row is the PC, not a printer's agent.** It
    was one row per printer (`print_agents.printer_id`, unique); the link now
    runs from `printers.agent_id`, so one PC carries any number of printers and
    a PC is enrolled before a printer is ever plugged into it. The table keeps
    its name -- renaming it would be churn for a word. A revoke and a fresh
    enrolment reuse this row rather than growing a history, because the history
    of who revoked what and when is the journal, which outlives the row and
    cannot be rewritten by the next enrolment.

    `label_uk` is the name people give the PC on the site, say
    «Збирання, лівий ПК»; empty means «show the hostname». `hostname` is what the PC calls
    itself, read on every poll from agent 1.1 on, so a rename by `hostnamectl`
    reaches the panel within one poll and nobody re-enrols for it.

    `key_hash` is `sha256` of the key the agent was given, 64 hex characters,
    and the key itself is never stored anywhere on this side. A 256-bit random
    secret does not need bcrypt: bcrypt buys time against a dictionary, and
    there is no dictionary to walk. NULL means «the panel made this row and no
    agent has enrolled yet» -- a state, not a defect, which is why the pair
    CHECK ties the hash and the enrolment date together instead of demanding
    both. `registered_*` is the panel's act, `enrolled_*` the agent's.

    `printers.agent_id` is RESTRICT: a PC that still carries a printer card is
    not forgotten, because the card would print to a key valid against nothing.
    Detach first, then forget -- the sentence the constraint carries says so.
    """

    __tablename__ = "print_agents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The name given on the site; empty until somebody names the PC.
    label_uk: Mapped[str] = mapped_column(String(80), nullable=False, server_default=sa_text("''"))
    # What the PC calls itself: sent at enrolment, and on every poll from 1.1.
    hostname: Mapped[str] = mapped_column(String(80), nullable=False, server_default=sa_text("''"))
    # The client address of the last poll, as the proxy forwarded it.
    address: Mapped[str | None] = mapped_column(String(45), nullable=True)

    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    registered_by_name: Mapped[str] = mapped_column(String, nullable=False)

    key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Written by every poll, so «is that PC alive» is a column and not a fact
    # held in one process's memory that a restart forgets.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    agent_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # sha1 of the canonical device list of the last poll that carried one: an
    # unchanged list writes no device row, so a hundred PCs polling every 25 s
    # cost one UPDATE each and nothing more.
    last_inventory_hash: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # When «ПК не на зв'язку» was sent for the current silence; cleared by the
    # next poll, so one silence is one message.
    offline_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_name: Mapped[str | None] = mapped_column(String, nullable=True)
    # «Не оновлювати цей ПК» («ПГ-6b», P-175 D10): no offer reaches it, the
    # automatic one or the button's.
    update_hold: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )

    printers: Mapped[list["Printer"]] = relationship("Printer", order_by="Printer.id")

    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_print_agents_key_hash"),
        CheckConstraint(
            "key_hash IS NULL OR key_hash ~ '^[0-9a-f]{64}$'",
            name="ck_print_agents_key_hash_len",
        ),
        CheckConstraint(
            "(key_hash IS NULL) = (enrolled_at IS NULL)", name="ck_print_agents_enrolled_pair"
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_by_name IS NULL)", name="ck_print_agents_revoked_pair"
        ),
    )


class StationDevice(Base):
    """One device a station PC reports: a printer, a scanner, a monitor.

    Batch «С» («С-2», 27.09.2026). Agent 1.1 walks the PC's USB and display
    connectors on every poll and sends what it finds; the server writes a row
    per device the first time it appears and keeps it, present or not, so the
    panel can say «сканер зник з 14:32» rather than simply stop listing it.

    `device_key` is how a device is recognised from poll to poll, built by
    `core.devices.device_key`: the USB serial when the device has one, else the
    port it sits in -- a wedge scanner without a serial that moves to another
    port is a new row and the old one reads absent, and the card says why.
    `kind` is the kernel's guess (`core.devices.classify`) until a person
    corrects it: a keyboard-class device is `hid` («клавіатура або сканер»)
    because the kernel cannot tell a wedge scanner from an office keyboard.

    `present` and `absent_since` move together (`ck_station_devices_absent_pair`)
    -- an absent device always says since when. `lost_notified_at` makes «зник»
    one message per disappearance. `printer_id` is set for a printer that has
    been attached to a card, and only for a printer.
    """

    __tablename__ = "station_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("print_agents.id", name="fk_station_devices_agent", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    device_key: Mapped[str] = mapped_column(String(160), nullable=False)
    bus_path: Mapped[str | None] = mapped_column(String(40), nullable=True)
    vendor_id: Mapped[str | None] = mapped_column(String(4), nullable=True)
    product_id: Mapped[str | None] = mapped_column(String(4), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(80), nullable=True)
    product: Mapped[str | None] = mapped_column(String(80), nullable=True)
    serial: Mapped[str | None] = mapped_column(String(120), nullable=True)
    label_uk: Mapped[str] = mapped_column(String(80), nullable=False, server_default=sa_text("''"))
    present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    absent_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    printer_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("printers.id", name="fk_station_devices_printer", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("agent_id", "device_key", name="uq_station_devices_agent_key"),
        UniqueConstraint("printer_id", name="uq_station_devices_printer"),
        CheckConstraint(
            "kind IN ('printer', 'scanner', 'hid', 'display', 'other')",
            name="ck_station_devices_kind",
        ),
        CheckConstraint("(absent_since IS NULL) = present", name="ck_station_devices_absent_pair"),
        CheckConstraint(
            "printer_id IS NULL OR kind = 'printer'", name="ck_station_devices_printer_kind"
        ),
        Index("ix_station_devices_agent_present", "agent_id", "present"),
    )


class AgentUpdate(Base):
    """One attempt to move a table PC's agent to a newer version («ПГ-6b», P-175 D11).

    The panel reads this row, not process memory: a deploy in the middle of a
    rollout must still know that version 1.4 failed on station-3 at 08:12, and
    «Версія 1.4 не запустилась 28.11 о 08:12» must still stand on the card the
    next morning. One row per offer: `offered` when the poll answer carried it,
    `staged` when the old agent said it is about to restart into the new one,
    then `done` (the new version said «running»), `failed` (it crashed, hung, or
    a check that proves the file bad refused it), `refused` (the PC said no
    before touching anything -- `busy` among the reasons) or `deferred` (no
    network on trial, or an offer nobody took within five minutes).

    `by` is `auto` (the guards of D6 said «now») or `button` («Оновити зараз»,
    `actor_name` says whose). At most one open attempt per PC, by the partial
    unique index -- the insert is `ON CONFLICT DO NOTHING` against it.

    CASCADE like `station_devices`: «Забути ПК» is allowed only for a revoked or
    never-enrolled PC, and its history of updates goes with its devices; what
    was done stays in the journal, which outlives the row.
    """

    __tablename__ = "agent_updates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("print_agents.id", name="fk_agent_updates_agent", ondelete="CASCADE"),
        nullable=False,
    )
    from_version: Mapped[str] = mapped_column(String(20), nullable=False)
    to_version: Mapped[str] = mapped_column(String(20), nullable=False)
    by: Mapped[str] = mapped_column(String(8), nullable=False)
    actor_name: Mapped[str | None] = mapped_column(String, nullable=True)
    offered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    staged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(String(10), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(16), nullable=True)

    __table_args__ = (
        CheckConstraint("by IN ('auto', 'button')", name="ck_agent_updates_by"),
        CheckConstraint(
            "state IN ('offered', 'staged', 'done', 'failed', 'refused', 'deferred')",
            name="ck_agent_updates_state",
        ),
        # The PC's history, newest first -- the poll's S9 and the panel's line.
        Index("ix_agent_updates_agent_offered", "agent_id", "offered_at"),
        Index(
            "uq_agent_updates_one_open",
            "agent_id",
            unique=True,
            postgresql_where=sa_text("state IN ('offered', 'staged')"),
        ),
    )


# =============================================================================
# THE SHOP FLOOR, SCANNED
# =============================================================================
#
# Batch «З» (redesigned 11.09.2026): every battery gets a serial and a QR label
# at the assembly station, and every station after it scans that label. It runs
# BESIDE the foreman's typed output rather than instead of it: nothing in these
# five tables writes `work_logs`, nothing in `work_logs` reads them, and the two
# are reconciled until they agree often enough to retire the typing.
#
# Migration a3f7d1c5e982 creates all five, the serial sequence and the two
# piece-bonus columns on `payroll_settings`.


class ProductionSettings(Base):
    """What the shop floor is building right now, in one row.

    `current_battery_id` is the article the assembly station mints serials for
    when its operator picks none — set from the panel by whoever runs the
    floor, read by every station. SET NULL rather than RESTRICT: a card taken
    out of the catalogue must not be refused because it was once the current
    article; the station then asks for a choice («Поточний виріб не вибрано»).

    The singleton shape of `payroll_settings` and `export_settings`, for their
    reason: one plant, one answer, and no second row to disagree with it.
    """

    __tablename__ = "production_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    current_battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "battery_configs.id",
            name="fk_production_settings_current_battery",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    # How long a person bound to a table may go without a scan before the
    # foremen are told («Р-18», owner 20.09.2026: «два часа»). 15..480 since
    # «АВ-2» (06.11.2026): the breaks no longer count towards the silence, so a
    # short threshold no longer fires on a smoke break the plant scheduled;
    # over eight hours outlasts the shift the notice is about.
    idle_after_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("120")
    )
    # «АВ-1»: when a defect share is a signal. A person's or an article's share
    # over the last `defect_alert_window_days` reaching `defect_alert_percent`,
    # and a table refused `refusal_streak` times in a row. Edited on «Якість».
    defect_alert_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("10")
    )
    defect_alert_window_days: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("7")
    )
    refusal_streak: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("3")
    )
    # How the assembly station picks a run («У-4»): `both` -- by order or by
    # article -- until the owner says `order`, and then only by order.
    assembly_pick_mode: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=sa_text("'both'")
    )
    # How many labels a run by order offers first («ДР-7», P-176 D5): the
    # confirm card opens with the smaller of this and the order's remainder.
    # Set on «Принтери та формати»; 200 is the mint's own ceiling.
    label_run_default_quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("10")
    )
    # When the day shift starts, and how long before it the person is told their
    # table («ТГ-1»). Set on «Система». `seat_notice` reads them; the production
    # day's boundary is `SHIFT_STARTS_HOUR`, another thing altogether. There is
    # no off value: the owner's word of 05.11.2026 is that the message stands.
    shift_start: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=sa_text("'08:45'")
    )
    seat_notice_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("30")
    )
    # «Етапи зі сканером» are each order's own since «ЗВ-5»
    # (`production_orders.scan_*`); the plant-wide ticks of «ЗВ-0a» were
    # dropped by «ЗВ-5c» (c3f8a1d6e924).
    # «Оновлювати агентів самостійно, коли стіл вільний» («ПГ-6b», P-175 D10),
    # on from the start, and the PC that takes a new version first (D8). NULL
    # is «the lowest id among the PCs that update themselves»; a PC forgotten
    # takes its choice with it.
    agent_auto_update: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    agent_canary_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "print_agents.id", name="fk_production_settings_agent_canary", ondelete="SET NULL"
        ),
        nullable=True,
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_production_settings_singleton"),
        CheckConstraint(
            "shift_start BETWEEN TIME '06:00' AND TIME '18:59' "
            "AND EXTRACT(SECOND FROM shift_start) = 0",
            name="ck_production_settings_shift_start",
        ),
        CheckConstraint(
            "seat_notice_minutes BETWEEN 5 AND 240",
            name="ck_production_settings_seat_notice",
        ),
        CheckConstraint(
            "shift_start - seat_notice_minutes * INTERVAL '1 minute' >= TIME '06:00'",
            name="ck_production_settings_seat_notice_window",
        ),
        CheckConstraint(
            "idle_after_minutes BETWEEN 15 AND 480", name="ck_production_settings_idle_after"
        ),
        CheckConstraint(
            "defect_alert_percent BETWEEN 1 AND 50",
            name="ck_production_settings_defect_alert_percent",
        ),
        CheckConstraint(
            "defect_alert_window_days BETWEEN 1 AND 31",
            name="ck_production_settings_defect_alert_window",
        ),
        CheckConstraint(
            "refusal_streak BETWEEN 2 AND 10", name="ck_production_settings_refusal_streak"
        ),
        CheckConstraint(
            "assembly_pick_mode IN ('both', 'order')", name="ck_production_settings_pick_mode"
        ),
        CheckConstraint(
            "label_run_default_quantity BETWEEN 1 AND 200",
            name="ck_production_settings_label_run_default_quantity",
        ),
    )


class Workplace(Base):
    """One table on the shop floor, named by the QR sticker laminated onto it.

    `code` is what the sticker encodes (`https://svarog.net.ua/w/<code>`), so it
    is a slug that never changes meaning — latin, digits and underscore, at
    most 16 characters, because it travels in a URL and nobody types it.
    `label_uk` is what people read («Зварка 2») and may be renamed freely.

    `station_kind` is which stage a scan at this table records. `assembly`
    mints serials and scans the filled holder once («П-1», 20.09.2026): a
    printed label is a blank until somebody scans it there on a pack, and that
    scan is what «зібрано» counts. NULL is a bench nobody has placed in the
    flow yet, and there the stage is the trade of whoever is standing at it
    («О-4», `production_service._effective_kind`) — a table that names its own
    kind always wins, because that kind is what the foreman set.
    `allowed_posts` is who may take it: NULL is
    anyone, which is every table until a foreman narrows one from the panel
    or his phone. A table is switched off (`is_active`) rather than
    deleted: `stage_events.workplace_id` points here, and where a scan happened
    is history that outlives the furniture.
    """

    __tablename__ = "workplaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    station_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    label_uk: Mapped[str] = mapped_column(String(80), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    # DEAD since «Я-19» (26.11.2026): no screen ever wrote it (every row 9999)
    # and nothing reads it any more -- every list of tables is in the scheme's
    # order (`core/table_order.py`). The column stays until a later migration
    # drops it; nothing may start reading it again.
    display_order: Mapped[int] = mapped_column(
        Integer, default=9999, server_default=sa_text("9999"), nullable=False
    )
    # When the table was first switched on («Я-19», plan P-161 D1). NULL is a
    # table that has never worked: still a draft of itself, its code may change
    # and it may be deleted. Once set it is never cleared -- the code is then on
    # stickers and in history for ever. Every door that switches a table on
    # stamps it (`production_service.switch_on`); the server default is for a
    # row written by hand or by an older script, which is presumed to have
    # worked: a hand-made row is fixed rather than deletable. The service writes
    # NULL explicitly for the table it creates switched off.
    first_on_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=True
    )

    # The printer that stands at this table. NULL is «no printer of its own» --
    # the plant-wide `printer_for_kind('unit_qr')`, which is how every table
    # printed before this column existed. SET NULL rather than RESTRICT: a
    # printer that is dismantled leaves the table standing, printing where the
    # plant prints, and the panel says so. Several tables may point at one
    # machine standing between them.
    printer_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("printers.id", name="fk_workplaces_printer", ondelete="SET NULL"),
        nullable=True,
    )

    # Which posts may take this table. NULL is «anyone», which is every
    # table until a foreman narrows one, and the empty array is normalised
    # to NULL on every write so «anyone» has one spelling. The shape is
    # `Specialization.trainee_next_posts`: post codes with no foreign key,
    # because PostgreSQL has none for array elements and because a code the
    # dictionary retires must keep refusing outsiders until a person edits
    # the list -- a cascade here would reopen the table the morning HR
    # tidied the dictionary. The panel checks a code against the dictionary
    # at the moment somebody types it and can answer for it.
    allowed_posts: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)

    __table_args__ = (
        UniqueConstraint("code", name="uq_workplaces_code"),
        CheckConstraint("code ~ '^[0-9a-z_]{1,16}$'", name="ck_workplaces_code"),
        CheckConstraint(
            "station_kind IS NULL OR station_kind IN "
            "('assembly', 'welding', 'soldering', 'testing', 'packing')",
            name="ck_workplaces_station_kind",
        ),
        CheckConstraint(
            "is_active = false OR first_on_at IS NOT NULL", name="ck_workplaces_first_on"
        ),
    )


class WorkplaceBinding(Base):
    """Who stands at which table, from when until when.

    A worker scans the table's QR with his own phone, and every scan at that
    station is credited to him until the binding is released. A row is closed,
    never rewritten: open is `released_at IS NULL`, and the two partial uniques
    make «one person per open table, one open table per person» a fact of the
    schema rather than of the service — two phones on one sticker in the same
    second is the race they settle.

    `release_reason` says why it ended: `left` (his own «Звільнити стіл»),
    `moved` (he bound to another table), `displaced` (somebody took this one),
    `shift_end` (the 23:50 job closes every open binding), `retired` (the
    table itself was switched off in the panel while he stood at it -- the
    panel's act, which none of the other four describes), `badge` (he freed it
    at the station by scanning his own badge twice, «КЯ-7»). `worker_id` is SET
    NULL like every pointer at a person here: a deleted card keeps the fact that
    the table was occupied, and the table CASCADEs because a binding to a table
    that no longer exists says nothing.
    """

    __tablename__ = "workplace_bindings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workplace_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_workplace_bindings_workplace", ondelete="CASCADE"),
        nullable=False,
    )
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_workplace_bindings_worker", ondelete="SET NULL"),
        nullable=True,
    )
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Who put this person at the table, when it was not the person («Р-18»,
    # 20.09.2026): a foreman seats somebody without a phone from the panel,
    # and a disputed credit is answered by who did the seating. NULL is the
    # person's own scan -- every phone binding, before and after.
    bound_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_workplace_bindings_bound_by", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "release_reason IS NULL OR release_reason IN "
            "('left', 'moved', 'displaced', 'shift_end', 'retired', 'badge')",
            name="ck_workplace_bindings_reason",
        ),
        # Both halves or neither: a closed binding with no reason is a table
        # nobody can say why it emptied, and an open one with a reason is a
        # release somebody forgot to stamp.
        CheckConstraint(
            "(released_at IS NULL) = (release_reason IS NULL)",
            name="ck_workplace_bindings_release",
        ),
        Index(
            "uq_workplace_bindings_open_wp",
            "workplace_id",
            unique=True,
            postgresql_where=sa_text("released_at IS NULL"),
        ),
        Index(
            "uq_workplace_bindings_open_worker",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("released_at IS NULL"),
        ),
        # «Who held table X at time T» (`production_reads.binding_at`, «СК-20»):
        # the closed rows are the history, and a replayed scan reads them.
        Index("ix_workplace_bindings_workplace_bound", "workplace_id", "bound_at"),
    )


class CanvasDocument(Base):
    """A drawing: the whole of it as one JSONB list of items («О-5», 26.09.2026).

    `hall` is the plan of the shop floor. An item is `{id, kind, x, y, w, h, z,
    payload}`, and a table on the plan names its `workplaces` row inside
    `payload` -- the row stays the one truth about the table, the drawing only
    says where it stands. One document rather than a row per item because the
    constructor saves the drawing as a whole: `version` is the optimistic lock,
    and a save drawn over an older version is refused instead of merged.
    `services/canvas_service.py` is the only writer and validates every item.
    """

    __tablename__ = "canvas_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_key: Mapped[str] = mapped_column(String(32), nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sa_text("'[]'::jsonb")
    )
    version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=sa_text("1"), nullable=False
    )
    # A copied name, like every actor column: the drawing keeps saying who
    # saved it after the account is gone.
    updated_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("doc_key", name="uq_canvas_documents_key"),
        CheckConstraint("doc_key ~ '^[a-z][a-z0-9_]{0,31}$'", name="ck_canvas_documents_key"),
        CheckConstraint("jsonb_typeof(items) = 'array'", name="ck_canvas_documents_items"),
        CheckConstraint("version >= 1", name="ck_canvas_documents_version"),
        # «Я-19»: a table drawn on the hall's scheme is a `workplaces` row, so
        # no item of the hall document names a table on paper any more.
        CheckConstraint(
            "doc_key <> 'hall' OR NOT (items @? '$[*].payload.planned_code')",
            name="ck_canvas_documents_hall_no_paper",
        ),
    )


class BatteryUnit(Base):
    """One physical battery, from the moment its label is printed.

    `serial` is ten digits: a nine-digit running number plus a Luhn check digit
    (`core/serials.py`), so one wrong digit in the typed fallback lands on no
    real pack. The running number comes from `battery_unit_serial_seq`, the
    first sequence in this schema, and it is deliberately NOT a server default
    here: the minting service calls `nextval` itself. Two assembly stations
    minting at once would collide on a Python max+1 (`DayExport._next_revision`
    is safe only because one job writes it); a sequence cannot, and it burns a
    number on rollback rather than reusing it — right for a serial.

    `current_stage` is a cache of the last accepted scan, kept so the board
    does not replay every event; the events are the truth. `rework_pass` counts
    passes through the line: the shift lead reopening a defect starts pass 2,
    and nine passes are eight reworks.

    `battery_id` is RESTRICT: a card with scanned units cannot be deleted, only
    taken out of production — the packs carry its name on their labels.
    `order_id` is written by the assembly pick by order («У-4»); a run picked
    by article leaves it NULL. `defect_reason` and
    `defect_stage` are text copies of the foreman's dictionary, not keys into
    it, for the reason `work_logs.defect_reason` is: a reason renamed next
    month must not rewrite why this pack failed. They survive `scrapped` — a
    pack is scrapped off the defect shelf and keeps why.
    """

    __tablename__ = "battery_units"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    serial: Mapped[str] = mapped_column(String(10), nullable=False)
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_battery_units_battery", ondelete="RESTRICT"),
        nullable=False,
    )
    order_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("production_orders.id", name="fk_battery_units_order", ondelete="SET NULL"),
        nullable=True,
    )
    current_stage: Mapped[str] = mapped_column(
        String(16), server_default=sa_text("'printed'"), nullable=False
    )
    rework_pass: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default=sa_text("1"), nullable=False
    )
    defect_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    defect_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    discarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discarded_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_battery_units_created_by", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("serial", name="uq_battery_units_serial"),
        CheckConstraint("serial ~ '^[0-9]{10}$'", name="ck_battery_units_serial"),
        CheckConstraint(
            "current_stage IN ('printed', 'assembled', 'welded', 'soldered', 'ready', "
            "'packed', 'defect', 'scrapped', 'discarded')",
            name="ck_battery_units_stage",
        ),
        CheckConstraint("rework_pass BETWEEN 1 AND 9", name="ck_battery_units_rework_pass"),
        CheckConstraint(
            "current_stage IN ('defect', 'scrapped') "
            "OR (defect_reason IS NULL AND defect_stage IS NULL)",
            name="ck_battery_units_defect_fields",
        ),
        CheckConstraint(
            "(current_stage = 'discarded') = (discarded_at IS NOT NULL) "
            "AND (discarded_at IS NULL) = (discarded_by_name IS NULL)",
            name="ck_battery_units_discarded_fields",
        ),
        # The board: work in progress by stage, and one article's packs by day.
        Index("ix_battery_units_stage_created", "current_stage", "created_at"),
        Index("ix_battery_units_battery_created", "battery_id", "created_at"),
        # An order's bar: its units by stage, one GROUP BY («У-3»). Partial,
        # because most packs on the plant were printed for no order.
        Index(
            "ix_battery_units_order_stage",
            "order_id",
            "current_stage",
            postgresql_where=sa_text("order_id IS NOT NULL"),
        ),
    )


class StageEvent(Base):
    """One scan: this pack passed this stage, at this table, under this person.

    Append-only, and `unit_id` is RESTRICT: a scan is a fact about a physical
    object, and deleting the object may not erase it. One exception, «П-8»
    (20.09.2026): a label erased for good takes its `reprint` rows with it,
    because a reprint is a fact about paper and the paper is being thrown
    away. The count survives on `erased_labels.reprints`; no scan ever does.
    One column moves after the fact, by hand and on the record:
    «Зарахувати іншому» («КЯ-4», 25.10.2026) repoints `worker_id` and
    `specialization_code` at the person who actually did the work, and writes
    what they said before into `stage_event_corrections` in the same
    transaction. The row is never deleted and its time, stage and table never
    change. `specialization_code` is
    copied at scan time and is not a key: `battery_role_bonuses` is priced per
    post, and a promotion next month must not reprice last month's scans (the
    `work_logs.defect_reason` precedent). `worker_id` is NULL when nobody was
    bound to the table — the event still moves the pack, and pays nobody.

    `reprint` is an event and not a stage a pack moves to: a second label for
    the same serial is a thing that happened, and this is the only place it is
    seen. The partial unique allows one welded and one soldered scan per pass;
    test results and reprints may repeat. A manual defect from the panel is a
    `tested_defect` event with source `manual`, which is why the defect columns
    belong to that stage alone. A defect a welder or a solderer finds at their
    own table («КЯ-1») is a `tested_defect` with source `found`, the table and
    the holder: a fact about the pack that counts as nobody's testing work.
    """

    __tablename__ = "stage_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_units.id", name="fk_stage_events_unit", ondelete="RESTRICT"),
        nullable=False,
    )
    stage: Mapped[str] = mapped_column(String(16), nullable=False)
    pass_no: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default=sa_text("1"), nullable=False
    )
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_stage_events_worker", ondelete="SET NULL"),
        nullable=True,
    )
    specialization_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_stage_events_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    source: Mapped[str] = mapped_column(String(12), nullable=False)
    defect_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    defect_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # The id the station minted for this beep («СК-20»): a scan the device kept
    # through an outage and sent again is answered with this row, never with a
    # second one. NULL for every scan sent without it.
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "stage IN ('assembled', 'welded', 'soldered', 'tested_ok', 'tested_defect', "
            "'reprint', 'packed')",
            name="ck_stage_events_stage",
        ),
        CheckConstraint(
            "source IN ('station', 'handheld', 'manual', 'found')", name="ck_stage_events_source"
        ),
        CheckConstraint("pass_no BETWEEN 1 AND 9", name="ck_stage_events_pass"),
        CheckConstraint(
            "stage = 'tested_defect' OR (defect_reason IS NULL AND defect_stage IS NULL)",
            name="ck_stage_events_defect_fields",
        ),
        # One pack's history, one person's day, one stage's day, and the scans
        # nobody was bound for — the last partial because it is the minority.
        Index("ix_stage_events_unit_scanned", "unit_id", "scanned_at"),
        Index("ix_stage_events_worker_scanned", "worker_id", "scanned_at"),
        Index("ix_stage_events_stage_scanned", "stage", "scanned_at"),
        # «АВ-1»: the last scan at one table, read at every refused scan there.
        Index("ix_stage_events_workplace_scanned", "workplace_id", "scanned_at"),
        Index(
            "ix_stage_events_unattributed",
            "scanned_at",
            postgresql_where=sa_text("worker_id IS NULL"),
        ),
        Index(
            "uq_stage_events_unit_stage_pass",
            "unit_id",
            "stage",
            "pass_no",
            unique=True,
            postgresql_where=sa_text("stage IN ('assembled', 'welded', 'soldered')"),
        ),
        Index(
            "uq_stage_events_client_id",
            "client_id",
            unique=True,
            postgresql_where=sa_text("client_id IS NOT NULL"),
        ),
    )


class StageEventCorrection(Base):
    """One scan credited to somebody else by hand («КЯ-4», «Зарахувати іншому», 25.10.2026).

    The owner (25.10.2026): whoever is «груп лидер, управляющий и выше» may
    put the book right when the scan landed on the wrong person — a pack
    scanned at a table somebody else was still bound to, a redo done by a man
    who was not signed in. The event's own `worker_id` is repointed (that is
    what every reader counts); this row keeps what it said before, who changed
    it, when and why, so the change can be read back and argued with.

    `event_id` is RESTRICT: a correction is evidence about a scan, and the
    scan may not disappear from under it. The three people are SET NULL with a
    text copy of each name, the `work_logs.defect_reason` rule — a card deleted
    next year must not rewrite who was credited in October.
    `to_specialization_code` is the new person's post at the moment of the
    correction: the premium is priced by the post the work is credited under.
    A reason is required and is at least five characters
    (`ck_stage_event_corrections_reason`), because «.» explains nothing.
    """

    __tablename__ = "stage_event_corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("stage_events.id", name="fk_stage_event_corrections_event", ondelete="RESTRICT"),
        nullable=False,
    )
    from_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workers.id", name="fk_stage_event_corrections_from_worker", ondelete="SET NULL"
        ),
        nullable=True,
    )
    from_worker_name: Mapped[str | None] = mapped_column(String, nullable=True)
    to_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_stage_event_corrections_to_worker", ondelete="SET NULL"),
        nullable=True,
    )
    to_worker_name: Mapped[str] = mapped_column(String, nullable=False)
    from_specialization_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_specialization_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    corrected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    corrected_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "workers.id", name="fk_stage_event_corrections_corrected_by", ondelete="SET NULL"
        ),
        nullable=True,
    )
    corrected_by_name: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "char_length(btrim(reason)) >= 5", name="ck_stage_event_corrections_reason"
        ),
        Index("ix_stage_event_corrections_event", "event_id"),
    )


class UnitCorrection(Base):
    """One pack moved to another article by hand («КЯ-14», «Змінити виріб», 30.10.2026).

    The owner (28.10.2026): a group leader and above opens a person's day,
    picks the packs that were scanned under the wrong article and changes it,
    with a reason. The 28.10 case: thirteen packs made under 3S6P that were
    6S3P, put right by a programmer's SQL. `battery_units.battery_id` is
    repointed (every reader -- the board, the norm, the balance, the order's
    bar -- reads it at read time); this row keeps what it said before, what it
    says now, who changed it, when and why. The twin of
    `stage_event_corrections`, and like it never deleted («Ш») -- except with
    its pack, when the programmer deletes a test pack («КЯ-8»).

    `unit_id` is RESTRICT: the pack may not disappear from under its record.
    Both articles and the corrector are SET NULL with a frozen text copy of
    each name, so a card deleted next year does not rewrite what the pack was
    in October. A reason is required, at least five characters after trimming
    (`ck_unit_corrections_reason`).
    """

    __tablename__ = "unit_corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_units.id", name="fk_unit_corrections_unit", ondelete="RESTRICT"),
        nullable=False,
    )
    from_battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "battery_configs.id", name="fk_unit_corrections_from_battery", ondelete="SET NULL"
        ),
        nullable=True,
    )
    from_battery_name: Mapped[str] = mapped_column(String(120), nullable=False)
    to_battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "battery_configs.id", name="fk_unit_corrections_to_battery", ondelete="SET NULL"
        ),
        nullable=True,
    )
    to_battery_name: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    corrected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    corrected_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_unit_corrections_corrected_by", ondelete="SET NULL"),
        nullable=True,
    )
    corrected_by_name: Mapped[str] = mapped_column(String(120), nullable=False)

    __table_args__ = (
        CheckConstraint("char_length(btrim(reason)) >= 5", name="ck_unit_corrections_reason"),
        # The pack's timeline reads its changes; the journal of a period, by time.
        Index("ix_unit_corrections_unit", "unit_id"),
        Index("ix_unit_corrections_corrected_at", "corrected_at"),
    )


class ErasedLabel(Base):
    """A label erased for good: the row is gone, the fact that it existed is not.

    Batch «П», item «П-8» (20.09.2026). A live label is a `battery_units` row;
    one discarded and then erased leaves this tombstone instead, so that
    «надруковано» for a past day keeps the number it always had. Every printed
    figure folds these rows back in by `printed_at` — erasing paper that was
    spent must not rewrite how much paper was spent.

    `serial` is unique because the sequence never hands a number out twice, not
    because this row is what stops it: `battery_unit_serial_seq` burns numbers
    on rollback and moves on regardless. The constraint records the invariant;
    it does not enforce it upstream.

    `battery_name`, `printed_by_name`, `discarded_by_name` and `erased_by_name`
    are text copies, the `work_logs.defect_reason` rule: a card renamed or a
    person deleted next month must not rewrite who printed this label in March.
    `battery_id` is RESTRICT for the reason `battery_units.battery_id` is — a
    card with erased labels is taken out of production, never deleted.
    `reprints` is how many `reprint` events went with the label; those rows are
    deleted with it, and this number is all that is left of them.
    """

    __tablename__ = "erased_labels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    serial: Mapped[str] = mapped_column(String(10), nullable=False)
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_erased_labels_battery", ondelete="RESTRICT"),
        nullable=False,
    )
    battery_name: Mapped[str] = mapped_column(String(120), nullable=False)
    printed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    printed_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_erased_labels_printed_by", ondelete="SET NULL"),
        nullable=True,
    )
    printed_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    discarded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    discarded_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    erased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    erased_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    reprints: Mapped[int] = mapped_column(
        SmallInteger, default=0, server_default=sa_text("0"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("serial", name="uq_erased_labels_serial"),
        CheckConstraint("serial ~ '^[0-9]{10}$'", name="ck_erased_labels_serial"),
        CheckConstraint(
            "printed_at <= discarded_at AND discarded_at <= erased_at",
            name="ck_erased_labels_order",
        ),
        CheckConstraint("reprints >= 0", name="ck_erased_labels_reprints"),
        # The list («Стерті»), the print figures that fold these rows back in,
        # and one person's own erased labels.
        Index("ix_erased_labels_erased", "erased_at"),
        Index("ix_erased_labels_printed", "printed_at"),
        Index("ix_erased_labels_printed_by", "printed_by_id", "printed_at"),
    )


class ScanRefusal(Base):
    """One scan a station door turned away, kept for good («КЯ-2», 25.10.2026).

    The Redis counter of «СК-2» keeps the class per table for a week and never
    the serial or the person; this row keeps both, because the owner asked to
    see who keeps scanning what the line refuses, and «це теж має зберігатися»
    -- so there is no purge job (the «Ш» rule: history is never deleted).

    `worker_id` is whoever held the table at that moment (the person a scan
    there would have paid), NULL for a free table; `worker_name` and
    `workplace_code` are text copies, the `work_logs.defect_reason` rule. Every
    key is SET NULL: a row about a refusal must never stop a table being
    retired, a card archived or a test pack deleted («КЯ-8»). `serial` holds ten
    digits when the scan had them -- `unit_id` then names the pack if it exists
    -- and `scanned_text` what a scanner typed that was not ten digits; a badge
    refusal carries neither, never the badge's token. `detail` is the sentence
    the station showed.
    """

    __tablename__ = "scan_refusals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_scan_refusals_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    workplace_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_scan_refusals_worker", ondelete="SET NULL"),
        nullable=True,
    )
    worker_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_units.id", name="fk_scan_refusals_unit", ondelete="SET NULL"),
        nullable=True,
    )
    serial: Mapped[str | None] = mapped_column(String(10), nullable=True)
    scanned_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    route: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[str] = mapped_column(String(400), nullable=False)
    source: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # «СК-20»: the station's id for the beep, so a resend is answered with this
    # row; and the status the station was answered, so the answer repeats
    # exactly. A `rate` refusal never keeps the id -- the scan behind it is
    # still to be recorded.
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    http_status: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "route IN ('scan', 'test-result', 'station-badge')", name="ck_scan_refusals_route"
        ),
        CheckConstraint(
            "reason IN ('duplicate', 'stage', 'defect', 'label', 'table', 'badge', 'rate', "
            "'other')",
            name="ck_scan_refusals_reason",
        ),
        CheckConstraint("serial IS NULL OR serial ~ '^[0-9]{10}$'", name="ck_scan_refusals_serial"),
        CheckConstraint("serial IS NULL OR scanned_text IS NULL", name="ck_scan_refusals_one_text"),
        CheckConstraint(
            "source IS NULL OR source IN ('station', 'handheld', 'manual')",
            name="ck_scan_refusals_source",
        ),
        CheckConstraint(
            "http_status IS NULL OR http_status BETWEEN 400 AND 499",
            name="ck_scan_refusals_http_status",
        ),
        # The period report, one person's, one table's, one pack's.
        Index("ix_scan_refusals_at", "at"),
        Index("ix_scan_refusals_worker_at", "worker_id", "at"),
        Index("ix_scan_refusals_workplace_at", "workplace_id", "at"),
        Index("ix_scan_refusals_unit_at", "unit_id", "at"),
        Index(
            "uq_scan_refusals_client_id",
            "client_id",
            unique=True,
            postgresql_where=sa_text("client_id IS NOT NULL"),
        ),
    )


class QualityAlert(Base):
    """One quality signal the floor was sent («АВ-1», 06.11.2026).

    `person`: a maker's defect share over the window reached the threshold;
    `article`: an article's did; `streak`: a table was refused `defects` scans
    in a row. The figures are the ones the message carried -- `total` and
    `percent` are NULL for a streak, which has no share -- and `text` is the
    sentence itself, unescaped, so «Якість» can show what was said. `recipients`
    is how many chats it went to: 0 is a signal nobody could receive, kept so
    the tab says so. Every key is SET NULL, and nothing deletes a row («Ш»).
    """

    __tablename__ = "quality_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_quality_alerts_worker", ondelete="SET NULL"),
        nullable=True,
    )
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_quality_alerts_battery", ondelete="SET NULL"),
        nullable=True,
    )
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_quality_alerts_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    window_days: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    defects: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 1), nullable=True)
    threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(String(1000), nullable=False)
    recipients: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))

    __table_args__ = (
        CheckConstraint("kind IN ('person', 'article', 'streak')", name="ck_quality_alerts_kind"),
        CheckConstraint("recipients >= 0", name="ck_quality_alerts_recipients"),
        # «Сигнали» on «Якість» and the digest's count, both by period.
        Index("ix_quality_alerts_at", "at"),
    )


class LabelRun(Base):
    """One press of a print button: who asked, where, how many, on what machine.

    Batch «М». One row per RUN, never per label -- 200 labels are one row with
    `requested = 200`, because the question this table exists to answer is «who
    printed three hundred labels at three in the morning», and a row per label
    would answer it three hundred times. The labels themselves are on packs in
    the shop; these rows are the only record that anybody printed at all.

    `printed` is NULL for a run on a `usb` printer: the server writes to a
    device node and is never told what came out, and a number nobody measured
    is not written down. An agent run is acknowledged label by label, so there
    the count is real. `unprinted` holds the serials an agent run did not
    confirm -- what «Надрукувати решту» reads, and NULL once the run is whole.

    `printer_code` is a text copy rather than a foreign key, the
    `work_logs.defect_reason` rule: renaming or retiring a printer must not
    rewrite what a person did last March. Both worker links are SET NULL for
    the same reason the events' are -- a card deleted leaves the run standing.
    """

    __tablename__ = "label_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workplace_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workplaces.id", name="fk_label_runs_workplace", ondelete="SET NULL"),
        nullable=True,
    )
    actor_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_label_runs_actor", ondelete="SET NULL"),
        nullable=True,
    )
    printer_code: Mapped[str] = mapped_column(String(40), nullable=False)
    label_kind: Mapped[str] = mapped_column(String(32), nullable=False)

    requested: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    printed: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    unprinted: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    # Which screen pressed the button: the wall station, a phone in the
    # cabinet, the foreman's wall tablet, or the control panel reprinting a
    # table's sticker.
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # «ДР-1» (P-166 D1, 26.11.2026): a unit run minted since then is a list of
    # numbered labels (`label_run_items`) with a state of its own --
    # `printing`, `stopped` (a fault, a stop at the table or a restart; the
    # table decides), `done`, `closed` (decided: the rest was not printed).
    # NULL on every row written before, and on every run that is not a unit
    # run. `stop_detail` is the cause in words; `confirm_mode` says what
    # «printed» rests on -- `ack` (the bytes reached the PC's printer node)
    # or, from «ДР-3», `printer` (the printer said «ready» after the label);
    # NULL where nothing confirms anything (the server's own printers).
    state: Mapped[str | None] = mapped_column(String(10), nullable=True)
    stop_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirm_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    parent_run_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("label_runs.id", name="fk_label_runs_parent", ondelete="SET NULL"),
        nullable=True,
    )
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_label_runs_battery", ondelete="SET NULL"),
        nullable=True,
    )
    order_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("production_orders.id", name="fk_label_runs_order", ondelete="SET NULL"),
        nullable=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("requested BETWEEN 1 AND 200", name="ck_label_runs_requested"),
        CheckConstraint(
            "printed IS NULL OR printed BETWEEN 0 AND requested", name="ck_label_runs_printed"
        ),
        CheckConstraint(
            "source IN ('station', 'phone', 'panel', 'tablet')",
            name="ck_label_runs_source",
        ),
        CheckConstraint(
            "state IS NULL OR state IN ('printing', 'stopped', 'done', 'closed')",
            name="ck_label_runs_state",
        ),
        CheckConstraint(
            "confirm_mode IS NULL OR confirm_mode IN ('printer', 'ack')",
            name="ck_label_runs_confirm_mode",
        ),
        Index("ix_label_runs_created", "created_at"),
        Index("ix_label_runs_actor_created", "actor_worker_id", "created_at"),
        # «ДР-6» (P-169): a table's «Передрукувати» reads its own runs, newest first.
        Index("ix_label_runs_workplace_created", "workplace_id", "created_at"),
        # «One run per printer» and «the table's unfinished run» (P-166 D3, D8)
        # read only the few open rows, never the history.
        Index(
            "ix_label_runs_printing_printer",
            "printer_code",
            postgresql_where=sa_text("state = 'printing'"),
        ),
        Index(
            "ix_label_runs_open_workplace",
            "workplace_id",
            postgresql_where=sa_text("state IN ('printing', 'stopped')"),
        ),
    )


class LabelRunItem(Base):
    """One numbered label of a unit run, and what became of it («ДР-1», P-166 D1).

    `position` is the label's place in the run, 1…n, the order it is printed
    in. `state`: `queued` (not handed to the printer yet), `sent` (in the
    printer's hands -- at most one per run), `printed`, `failed` (the
    transport refused it: no paper for certain), `unconfirmed` (it was in the
    printer when the fault or the restart came: maybe paper -- the system
    never erases such a label), `dropped` (the run was closed without it; its
    unit was erased by the label bin's own delete). `confirmed_by` says how
    «printed» is known: `ack`, `printer`, `person`, `scan`.

    `serial` is a text copy, not a key to `battery_units`: a dropped label's
    unit is gone and its row here is all that says the number was minted.
    """

    __tablename__ = "label_run_items"

    run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("label_runs.id", name="fk_label_run_items_run", ondelete="CASCADE"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    serial: Mapped[str] = mapped_column(String(10), nullable=False)
    state: Mapped[str] = mapped_column(String(12), nullable=False)
    confirmed_by: Mapped[str | None] = mapped_column(String(8), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("position BETWEEN 1 AND 200", name="ck_label_run_items_position"),
        CheckConstraint(
            "state IN ('queued', 'sent', 'printed', 'failed', 'unconfirmed', 'dropped')",
            name="ck_label_run_items_state",
        ),
        CheckConstraint(
            "confirmed_by IS NULL OR (state = 'printed' "
            "AND confirmed_by IN ('printer', 'ack', 'person', 'scan'))",
            name="ck_label_run_items_confirmed_by",
        ),
        UniqueConstraint("run_id", "serial", name="uq_label_run_items_run_serial"),
        Index("ix_label_run_items_serial", "serial"),
    )


# =============================================================================
# THE INSTRUCTIONS
# =============================================================================
#
# Batch «З», item «З-11» («И-4» until 11.09.2026). How a job is done at a bench,
# written once by whoever runs the system and read at the bench itself: on a
# worker's phone, in the cabinet, and in the drawer of a station tablet that
# holds nothing but the kiosk cookie. Two tables and no third: an instruction
# belongs to a post, to an article, or to both, and the two orderings indexed
# below ARE the two ways a person looks for one.


class Instruction(Base):
    """One written instruction: a title, a markdown body, and whom it is for.

    `spec_code` and `battery_id` are the two ways in, and at least one of them
    is always filled (`ck_instructions_scope`): an instruction addressed to
    nobody appears in neither list, and the screens have no third place to put
    it. Both are SET NULL, so deleting the only post or the only card an
    instruction is filed under is refused by that same CHECK — the director is
    told the instruction still belongs there instead of watching it vanish
    from both lists. `spec_code` follows a renamed post (ON UPDATE CASCADE),
    the code `workers.specialization` carries.

    `is_published` is false until somebody says otherwise. A draft is visible
    to MANAGE_SYSTEM holders only, so an instruction can be written over two
    evenings without the shop floor reading half of it.

    `body_md` is markdown and nothing else. The viewer renders it without raw
    HTML, so a `<script>` typed into it arrives on the screen as text.
    """

    __tablename__ = "instructions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body_md: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=sa_text("''")
    )
    spec_code: Mapped[str | None] = mapped_column(
        String,
        ForeignKey(
            "specializations.code",
            name="fk_instructions_spec",
            ondelete="SET NULL",
            onupdate="CASCADE",
        ),
        nullable=True,
    )
    battery_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_instructions_battery", ondelete="SET NULL"),
        nullable=True,
    )
    # «process», «safety», «quality» or «equipment». A CHECK and not an enum
    # type, the house rule stated at the top of this file.
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    # One column for both lists. The director drags inside one post's or one
    # article's list, and the positions written are the order in either; 9999
    # is «end of the list», relied on only by raw SQL inserts.
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("9999")
    )
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa_text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('process', 'safety', 'quality', 'equipment')", name="ck_instructions_kind"
        ),
        CheckConstraint(
            "spec_code IS NOT NULL OR battery_id IS NOT NULL", name="ck_instructions_scope"
        ),
        CheckConstraint("btrim(title) <> ''", name="ck_instructions_title_not_blank"),
        # The two navigation prototypes, one index each: a post's list and an
        # article's list, both read in the director's order.
        Index("ix_instructions_spec_order", "spec_code", "display_order"),
        Index("ix_instructions_battery_order", "battery_id", "display_order"),
    )


class InstructionMedia(Base):
    """One photograph, video or 3D model attached to an instruction.

    A table of its own for the reason `CatalogMedia` gives: the list of
    instructions is read on every phone that opens the tab, and a blob beside
    the title would be dragged across the wire by every one of those reads.
    The list selects this table's metadata columns by name; `content` is read
    only when a browser asks for the file itself.

    In Postgres, for the catalogue's reason too: the backend has no disk that
    survives a rebuild, and the database has a verified nightly backup. The
    cost is stated where it lands — a 50 MB video is 50 MB in every nightly
    dump, which is why the backup report warns above a size (docs/backups.md).

    What `content` holds is decided by `kind` alone:

    - photo: WebP re-encoded from the upload at 1600 px; `thumb` the 512 px one.
    - video: the uploaded bytes exactly, once ffprobe found a stream a browser
      plays; `thumb` a WebP poster frame, or NULL when ffmpeg could not take one.
    - model3d: the stamped GLB gzipped at level 9 and served with
      `Content-Encoding: gzip` — the catalogue's shape without its column,
      since the kind already says it. `thumb` is NULL: the backend image has
      no renderer.

    `byte_count` (the column is `bytes`) is the length a person would see if
    they saved the file — DECOMPRESSED for a model, as `catalog_media.byte_size`
    is — and its CHECK is the ceiling the upload route enforces before it
    decodes anything. `sha256` is of those same bytes and is the ETag.
    """

    __tablename__ = "instruction_media"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instruction_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("instructions.id", name="fk_instruction_media_instruction", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    content_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # What the file was called on the uploader's machine, shown under the
    # thumbnail. A label, never a path.
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    # Renamed on the Python side only: a class attribute called `bytes` would
    # shadow the builtin that the two blob annotations in this class name.
    byte_count: Mapped[int] = mapped_column("bytes", Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    thumb: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("9999")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('photo', 'video', 'model3d')", name="ck_instruction_media_kind"),
        # 50 MiB, the upload ceiling, as schema: nothing that bypasses the
        # route can put a larger file into the nightly dump either.
        CheckConstraint("bytes BETWEEN 1 AND 52428800", name="ck_instruction_media_bytes"),
        Index("ix_instruction_media_instruction_order", "instruction_id", "display_order"),
    )


# =============================================================================
# THE SHOP FLOOR'S SOUND
# =============================================================================
#
# The plant has a radio playing all day and a set of spoken announcements that
# interrupt it — «перекур», «обід», the end of the shift. Until now both lived
# on the server outside this application: MPD plays the stream, a systemd unit
# called factory-announcer read a JSON file of times, and adding a break meant
# an SSH session, ElevenLabs in a browser tab and an scp (owner, 25.08.2026:
# «мы просто берем, добавляем и все» — describing what he wanted instead).
#
# The radio itself stays out there, and deliberately: MPD and its watchdog keep
# the music on through a deploy, a backend crash and a rebuild of this image.
# What moves in here is everything a person edits — which station, what is said,
# and when.


class RadioStation(Base):
    """One internet radio stream the shop floor can be switched to.

    A table rather than a list in the code because the point of the feature is
    that the owner changes it without a deploy. The stream that was playing
    when this was written (Radio ROKS) is seeded by the migration, so the first
    screen is not an empty list.
    """

    __tablename__ = "radio_stations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    stream_url: Mapped[str] = mapped_column(String, nullable=False)
    # The order the buttons appear in on the panel, which is the owner's taste
    # and not something to derive from the name.
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("name", name="uq_radio_stations_name"),)


class AnnouncementSlot(Base):
    """One thing the shop floor is told, and the time of day it is told at.

    The audio is stored here beside the text, in the same row, for the reason
    the whole feature exists: synthesis costs money and needs the internet, and
    neither is available at 10:20 when the announcement has to play. The mp3 is
    made once, when the text is saved, and after that a break announcement is a
    local file read from the database.

    `audio_hash` is what makes «once» honest. It covers the text, the voice and
    the reading speed, so a row whose hash no longer matches its content is a
    row whose audio is stale — the panel shows that, and the scheduler still
    plays what it has rather than going silent over a wording change nobody
    regenerated. An uploaded recording has no hash: it was not derived from the
    row, so nothing about the row can put it out of date.

    `audio` is nullable because a failed synthesis must not lose the words.
    Saving the text always succeeds; the mp3 can be retried from the panel.
    """

    __tablename__ = "announcement_slots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Time of day, no date and no timezone: this is «20 past ten every day»,
    # read against Europe/Kyiv wall-clock time by the dispatcher (invariant 2).
    time: Mapped[time] = mapped_column(Time, nullable=False)
    text: Mapped[str] = mapped_column(String, nullable=False)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    # The two-tone chime before the words. Off by default: seventeen of these a
    # day, each announced by a ding-dong, is what makes people stop hearing it.
    chime: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    # Playback loudness for THIS slot, percent of the recording. NULL means
    # «як загальна гучність» — the row follows audio_settings.announce_gain,
    # and keeps following it when that knob moves. Owner, 28.08.2026: the
    # morning wake-up call and the quiet end-of-shift note are not the same
    # loudness decision. Applied at playback, like the global gain: the stored
    # mp3 stays the -14 LUFS master.
    gain: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # How fast THIS announcement is read, percent of the synthesiser's natural
    # pace, exactly like `gain` above: NULL means «як загальний» — the row
    # follows audio_settings.speech_tempo and keeps following it when that knob
    # moves («К-N12», owner 11.09.2026: the safety notice is not read at the
    # speed of the lunch call). Baked into the mp3 at synthesis like the global
    # tempo, so a change here makes the row stale and the panel says so. Same
    # bounds as ck_audio_settings_speech_tempo; message in CONSTRAINT_MESSAGES.
    tempo: Mapped[int | None] = mapped_column(Integer, nullable=True)

    audio: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    audio_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    # Which ElevenLabs voice said it, kept per row rather than only globally:
    # changing the house voice must not silently make every existing mp3 a lie
    # about itself.
    voice_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Where the bytes in `audio` came from. 'tts' is a machine reading `text`;
    # 'upload' is a file somebody recorded and sent up, asked for by the owner
    # on 29.08.2026 («поле куда можно прикрепить свой файл»). The distinction
    # is not cosmetic: for an uploaded recording the text is a caption, so
    # editing it cannot make the audio stale, and nothing re-synthesises the
    # row behind the owner's back. Pressing «Озвучити» puts it back to 'tts'.
    # `default` as well as `server_default`: without the Python-side one a
    # freshly inserted row leaves this column expired, and reading it back —
    # which `is_stale` does on every listing — is a lazy load, which under
    # async SQLAlchemy is a MissingGreenlet rather than a value.
    audio_source: Mapped[str] = mapped_column(
        String(10), nullable=False, default="tts", server_default=sa_text("'tts'")
    )
    # «ОГ-2» (24.12.2026): the one Kyiv date this slot plays on; NULL is every
    # day. A recording for one day used to need a hand to switch the row off
    # afterwards, or it played again tomorrow. That the moment is still ahead
    # when it is saved is a rule of the route: a CHECK cannot know the clock.
    play_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        # The dispatcher asks "what is due at this minute" once a minute, all
        # day, and the panel lists the day in this order.
        Index("ix_announcement_slots_time", "time"),
        # Same bounds and the same reasons as ck_audio_settings_announce_gain;
        # NULL is allowed because NULL is «як загальна», not a loudness.
        CheckConstraint(
            "gain IS NULL OR (gain >= 100 AND gain <= 300)",
            name="ck_announcement_slots_gain",
        ),
        # The bounds of the plant-wide tempo, for the same reason it has them;
        # NULL is allowed because NULL is «як загальний», not a speed.
        CheckConstraint(
            "tempo IS NULL OR (tempo >= 60 AND tempo <= 110)",
            name="ck_announcement_slots_tempo",
        ),
        CheckConstraint(
            "audio_source IN ('tts', 'upload')",
            name="ck_announcement_slots_audio_source",
        ),
    )


class AnnouncementPlay(Base):
    """One announcement that was sent to the speakers, and how it ended («ОГ-1»).

    The owner, 24.12.2026: the site must show that an announcement played. Until
    then the only proof was the backend container's log, which dies with the
    container at every deploy. A table and not columns on the slot: «missed» is
    a question about a day, and the history outlives an edited or deleted slot.
    Kept forever («Ш»); eighteen slots a day are ≈ 6 600 rows a year.

    Written by `announce_service.play_audio` alone, one row after a play ended,
    also when it failed. `slot_id` is NULL for free text said from the panel
    and for a slot deleted since; the text is a copy of the moment. `sink` is
    what the device calls itself, NULL when there was none. The length is not
    stored: it is `finished_at - started_at`.
    """

    __tablename__ = "announcement_plays"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    slot_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("announcement_slots.id", name="fk_announcement_plays_slot", ondelete="SET NULL"),
        nullable=True,
    )
    slot_time: Mapped[time] = mapped_column(Time, nullable=False)
    text: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sink: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        CheckConstraint("source IN ('schedule', 'manual')", name="ck_announcement_plays_source"),
        CheckConstraint(
            "(ok AND error IS NULL) OR (NOT ok AND error IS NOT NULL)",
            name="ck_announcement_plays_error_iff_failed",
        ),
        Index("ix_announcement_plays_started_at", sa_text("started_at DESC")),
        # The panel's question per slot: its latest row, and the ok one before it.
        Index("ix_announcement_plays_slot_started", "slot_id", sa_text("started_at DESC")),
    )


class AudioSettings(Base):
    """The knobs that apply to every announcement, in a single row.

    A one-row table (`id = 1`, enforced by a CHECK) rather than environment
    variables, because all of these are things the owner tunes by standing in
    the workshop and listening — and a deploy to try 15 % instead of 10 % is
    not a thing anyone would do.
    """

    __tablename__ = "audio_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # NULL means "no voice chosen yet" — the panel asks for one before it will
    # synthesise anything.
    voice_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # What the radio is turned down to while something is being said, in
    # percent of its current volume. The old systemd announcer used 35 and the
    # owner could not make out the words over it (25.08.2026).
    duck_percent: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("10"))
    # How much louder than the recording itself the announcement leaves the
    # speakers, in percent — 100 is the file as `audio_pipeline` made it. The
    # recordings are correct (-14 LUFS, EBU R128) and the workshop is still a
    # workshop: the owner asked for two to two and a half times that on
    # 28.08.2026, so the boost lives here rather than in the synthesis, where
    # it would mean re-buying seventeen slots to change one number.
    announce_gain: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("250")
    )
    # How fast the synthesiser reads, in percent of its natural pace. The owner,
    # 29.08.2026: «очень бистро читает». ElevenLabs has no tempo control of its
    # own, so this is an ffmpeg `atempo` stage in the loudness pipeline — which
    # means it applies to the gTTS fallback too, and to nothing that was
    # uploaded as a finished recording. Baked into the mp3 at synthesis, unlike
    # the two loudness knobs: stretching a file at playback would cost a
    # decode on every announcement, and the tempo is a decision made once.
    speech_tempo: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=sa_text("100")
    )
    # The chime before an announcement, when somebody has uploaded one. NULL is
    # the ding-dong baked into the image (`public/sounds/ding_dong.mp3`), which
    # is what the plant has always used. Here rather than on disk because
    # replacing a file inside the image is a deploy, and the owner asked
    # (29.08.2026) to be able to «загрузить свой» gong from the panel.
    gong_audio: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_audio_settings_singleton"),
        CheckConstraint(
            "duck_percent >= 0 AND duck_percent <= 100", name="ck_audio_settings_duck_percent"
        ),
        # The floor is 100 because there is no reason to play an announcement
        # quieter than it was recorded — that is what the ducking is for. The
        # ceiling is 300 because beyond it the limiter is doing all the work
        # and the extra decibels arrive as distortion, which is the exact
        # complaint («звук как из бочки») that loudnorm was introduced to end.
        CheckConstraint(
            "announce_gain >= 100 AND announce_gain <= 300",
            name="ck_audio_settings_announce_gain",
        ),
        # 100 is the voice as the synthesiser reads it, and the complaint was
        # that this is too fast — so the useful range is downwards. The floor
        # is 60 because below it `atempo` starts smearing consonants and the
        # announcement is less intelligible, not more; the ceiling is 110
        # rather than 100 only so somebody who overshot can step back up past
        # the default without hunting for the exact number.
        CheckConstraint(
            "speech_tempo >= 60 AND speech_tempo <= 110",
            name="ck_audio_settings_speech_tempo",
        ),
    )


class KioskSettings(Base):
    """The one password every wall tablet trades for its year-long cookie.

    A single row (`id = 1`, enforced like `audio_settings`) rather than the
    `TABLET_KIOSK_PASSWORD` variable it replaces, because changing that
    variable meant a GitHub secret, a deploy, and the owner asking somebody
    else to do both. The migration seeds this row FROM the variable, so the
    day this ships nothing about the plant's tablets changes.

    `version_tag` is the value the kiosk cookie carries as `kiosk_ver`. It is
    seeded with the legacy HMAC fingerprint of the env password — that is what
    keeps the three tablets' existing cookies alive across the cutover — and
    every later password write replaces it with a fresh random tag, which is
    what makes changing the password revoke every cookie bought with the old
    one. The tag is compared, never derived, so it carries no information
    about the password at all.
    """

    __tablename__ = "kiosk_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # bcrypt via core/passwords, like every management password. NULL means no
    # password is set and every device may act as a kiosk — the fail-open
    # state the env variable had when unset, said in the schema.
    password_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    version_tag: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (CheckConstraint("id = 1", name="ck_kiosk_settings_singleton"),)


class TabletScreenSettings(Base):
    """When the table tablets' screens are on, for all of them at once («Т-13a», P-143 D1).

    One row (`id = 1`). The plant has no night shift, so the hours are one
    working day -- `on_at < off_at` is a CHECK; the day a night shift appears
    the rule is redesigned, not bent. `weekdays` is a bitmask, bit 0 = Monday
    (Mon-Sat = 63). `override` is the manual «Увімкнути» / «Вимкнути» pressed on
    «Пристрої»: it holds until `override_until`, or with a NULL end until the
    next press when the schedule is off. The target a tablet follows is
    `services/tablet_screen.target`, the server's copy of the shell's clock.
    """

    __tablename__ = "tablet_screen_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    by_schedule: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    on_at: Mapped[time] = mapped_column(Time, nullable=False, server_default=sa_text("'07:00'"))
    off_at: Mapped[time] = mapped_column(Time, nullable=False, server_default=sa_text("'19:00'"))
    weekdays: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=sa_text("63")
    )
    override: Mapped[str | None] = mapped_column(String(3), nullable=True)
    override_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_tablet_screen_settings_updated_by", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_tablet_screen_settings_singleton"),
        CheckConstraint("on_at < off_at", name="ck_tablet_screen_settings_hours"),
        CheckConstraint(
            "override IS NULL OR override IN ('on', 'off')",
            name="ck_tablet_screen_settings_override",
        ),
        CheckConstraint(
            "override_until IS NULL OR override IS NOT NULL",
            name="ck_tablet_screen_settings_until",
        ),
        CheckConstraint("weekdays BETWEEN 0 AND 127", name="ck_tablet_screen_settings_weekdays"),
    )


class TabletShellSettings(Base):
    """The tablets' service PIN, as its record only («Т-14», P-154 D5).

    One row (`id = 1`). The PIN itself is never stored: PBKDF2-HMAC-SHA256 at
    `pin_iterations` rounds (600 000 when written) over 16 random bytes of
    `pin_salt` gives the 32 bytes of `pin_hash`, exactly what the shell's
    `PBEKeySpec(pin, salt, iterations, 256)` recomputes on the tablet. The record
    leaves the server only in the shell's own orders answer (D2.2), never in a
    beat. The four of the record are all there or none; `pin_set_by_id` stays
    outside that rule, because its key sets NULL when the person is removed.
    """

    __tablename__ = "tablet_shell_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pin_salt: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    pin_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    pin_iterations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pin_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pin_set_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_tablet_shell_settings_pin_set_by", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_tablet_shell_settings_singleton"),
        CheckConstraint(
            "(pin_salt IS NULL AND pin_hash IS NULL AND pin_iterations IS NULL "
            "AND pin_set_at IS NULL) "
            "OR (pin_salt IS NOT NULL AND pin_hash IS NOT NULL AND pin_iterations IS NOT NULL "
            "AND pin_set_at IS NOT NULL AND octet_length(pin_salt) >= 16 "
            "AND octet_length(pin_hash) = 32)",
            name="ck_tablet_shell_settings_pin_whole",
        ),
        CheckConstraint(
            "pin_iterations IS NULL OR pin_iterations BETWEEN 600000 AND 2000000",
            name="ck_tablet_shell_settings_pin_rounds",
        ),
    )


class PayrollSettings(Base):
    """The plant's payroll settings, in one row: the default rate and the premium.

    It held the two hourly rates from 29.08.2026 (batch «Д6», out of the
    browser's `localStorage`) until «Щ» (16.10.2026) made the rates a list,
    `pay_rates`, with a post pointing at one. What stays here is the facts that
    are singletons: which rate prices a day with no known post, and the three
    numbers of the premium for exceeding the norm («ПР-1», 07.11.2026).

    What was actually paid is not here. `salary_report_runs` records what each
    workbook was priced with, `paid_days` freezes the rate on every receipt
    line and `premium_payouts` the coefficient on every premium — because the
    rate can change tomorrow and a receipt handed over yesterday must keep
    saying what was handed over.
    """

    __tablename__ = "payroll_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The rate that prices a day whose post is unknown, legacy or empty and the
    # pooled deleted rows, and the one a new post is born on («Щ»). The pair of
    # integers it replaces became the two seeded rows of `pay_rates`.
    default_pay_rate_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "pay_rates.id", name="fk_payroll_settings_default_pay_rate_id", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # «Премія від, % норми» (batch «З», a3f7d1c5e982; relabelled by «ПР-1»): a
    # payout period earns a premium only when its percent is above this —
    # below 100 the plant would pay for falling short, above 200 nobody would
    # ever reach it. The name stays from the retired piece bonus, whose switch
    # `piece_bonus_enabled` the «ПР-1» migration dropped.
    piece_bonus_threshold: Mapped[int] = mapped_column(
        SmallInteger, default=105, server_default=sa_text("105"), nullable=False
    )
    # The owner's 1,3 (В-100): the premium is this times the period's Σ Δ.
    # A setting, not a constant, and frozen on every receipt.
    premium_coefficient: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), default=Decimal("1.30"), server_default=sa_text("1.30"), nullable=False
    )
    # The switch is a date: NULL is off (the migration leaves it NULL, so the
    # deploy moves no money), and days before it earn nothing — a boolean
    # would have paid a premium on days whose salary was settled under the
    # old rule.
    premium_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    # «Виплати ведуться з» («БХ-5», a4e7c2b9d153): the plant pays cash outside
    # the system, so a worked day with no receipt is debt only on or after this
    # date. NULL — the plant's state at the deploy — counts no debt at all.
    payouts_from: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_payroll_settings_singleton"),
        CheckConstraint(
            "piece_bonus_threshold BETWEEN 100 AND 200",
            name="ck_payroll_settings_bonus_threshold",
        ),
        CheckConstraint(
            "premium_coefficient BETWEEN 1.00 AND 3.00",
            name="ck_payroll_settings_premium_coefficient",
        ),
    )


class PayRate(Base):
    """One salary rate of the list «Ставки зарплати» («Щ», 16.10.2026).

    The two hourly prices of `payroll_settings` became rows: a post points at
    one (`specializations.pay_rate_id`), the singleton names the default. The
    amount is not here -- it is dated, in `pay_rate_amounts`, so a raise
    «з 1 листопада» prices October's unpaid days at October's amount.

    Retired, never deleted (the «Ш» rule): days were priced by it. Retiring is
    refused while a post points at it or while it is the default
    (`services/pay_rates.py`), so a retired rate prices nothing live.
    """

    __tablename__ = "pay_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label_uk: Mapped[str] = mapped_column(String(60), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_pay_rates_created_by_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_pay_rates_retired_by_id", ondelete="SET NULL"),
        nullable=True,
    )
    retired_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        # Over every row, retired ones included: a retired name comes back
        # through «Повернути», never as a second row.
        Index("uq_pay_rates_label", func.lower(sa_text("label_uk")), unique=True),
    )


class PayRateAmount(Base):
    """A rate's amount per hour from a date.

    The amount on a day is the row with the greatest `valid_from` not after
    it, or the earliest row when the day precedes them all -- a rate prices
    every day that exists. A row that has not started may be replaced or
    withdrawn; one that has started is history, corrected by a new row.
    """

    __tablename__ = "pay_rate_amounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rate_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("pay_rates.id", name="fk_pay_rate_amounts_rate_id", ondelete="RESTRICT"),
        nullable=False,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    set_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_pay_rate_amounts_set_by_id", ondelete="SET NULL"),
        nullable=True,
    )
    set_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_pay_rate_amounts_amount"),
        UniqueConstraint("rate_id", "valid_from", name="uq_pay_rate_amounts_from"),
    )


class WorkerPayRate(Base):
    """One person's own hourly amount from a date («Щ», the owner's answer (2)).

    It wins over the post's rate on every day from `valid_from` until the
    person's next entry. A NULL amount is the entry «за посадою» that ends a
    personal rate from its date. A started entry is never deleted: the list is
    the history the «Оплати» tab of the person's card shows. One that has not
    started yet may be replaced or withdrawn (journaled), as a rate's amount may.
    """

    __tablename__ = "worker_pay_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # CASCADE: persons are archive-only since «Ш-3», so it never fires on the
    # plant; a test database deleting a fixture person must not trip on it.
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_pay_rates_worker_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    set_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_pay_rates_set_by_id", ondelete="SET NULL"),
        nullable=True,
    )
    set_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint("amount IS NULL OR amount > 0", name="ck_worker_pay_rates_amount"),
        UniqueConstraint("worker_id", "valid_from", name="uq_worker_pay_rates_from"),
    )


class WorkerEmploymentKind(Base):
    """One person's «Оформлення» from a date («Ж-9», P-138 D1).

    The shape of `worker_pay_rates` and its rule: the kind on a day is the row
    with the greatest `valid_from` not after it, or the earliest row when the
    day precedes them all; a person with no row is «не вказано». A NULL kind is
    «не вказано» from that date. `workers.employment_kind` / `_since` stay what
    every screen reads, and the newest row always equals the card.

    `services/employment_history.py` is the one writer and the one reader —
    `tests/test_employment_history.py` holds that. Rows are added, never
    edited by hand or deleted: a second change on one date replaces the first
    (`uq_worker_employment_kinds_from`), as the migration's fill does.
    """

    __tablename__ = "worker_employment_kinds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # CASCADE for the reason `worker_pay_rates` gives: persons are archive-only.
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_employment_kinds_worker_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    set_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_employment_kinds_set_by_id", ondelete="SET NULL"),
        nullable=True,
    )
    set_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IS NULL OR kind IN ('official', 'unofficial', 'trainee')",
            name="ck_worker_employment_kinds_kind",
        ),
        UniqueConstraint("worker_id", "valid_from", name="uq_worker_employment_kinds_from"),
    )


class WorkerUiSettings(Base):
    """How one person wants their own screens to look.

    A table of its own rather than columns on `workers`, for the reason
    `WorkerPhoto` gives above: `select(Worker)` runs every two minutes on every
    management screen and every foreman tablet, and a preference nobody is
    asking about would ride along on all of it. This is read once, by the
    session check, and written when somebody flips a switch.

    A row is created on the first write, never on registration: no row means
    the shipped defaults, which is exactly what a person who has never opened
    «Налаштування» wants. Every column therefore has to be NOT NULL with a
    server default that reads as «as it always was», and every future setting
    is a new column of the same shape. Deliberately not a JSON blob — nothing
    else in this schema is one, and a column can be constrained, defaulted and
    read by a migration.

    The theme is not here. That one is per BROWSER on purpose (`localStorage`,
    `theme/useTheme.ts`): a person on the office desktop in daylight and the
    same person on a tablet in the shop want different answers, and a shared
    row would make the second machine argue with the first.
    """

    __tablename__ = "worker_ui_settings"

    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", ondelete="CASCADE", name="fk_worker_ui_settings_worker_id"),
        primary_key=True,
    )
    # «Підсвічувати оформлення» — the green/red/amber wash behind a person's
    # card on the attendance screens. On by default because that is how the
    # screens have looked since batch «В»; the owner asked on 29.08.2026 for a
    # way to turn it off per account, not for it to go.
    show_employment_tint: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    # Which of the roster's two lists this person sees — «присутні» and
    # «відсутні» («К-N11», owner 11.09.2026; the control is F3's). Here and
    # not in `localStorage` because a shared tablet's browser would remember
    # the last foreman's choice rather than this one's. Both true by default,
    # like every column here; plain NOT NULL booleans, so no named constraint
    # and no CONSTRAINT_MESSAGES line (b5d7f9a2c368).
    show_present: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    show_absent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    # When this person last pressed «Прочитано» under «Нововведення» («Р-24»,
    # 20.09.2026). The one nullable column here, and on purpose: NULL is
    # «never», which shows every entry once -- there is no server default
    # that reads as «as it always was» for a list that did not exist.
    seen_changes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkerNotificationPrefs(Base):
    """Which notifications one person wants to receive.

    «К-N17» (owner, 11.09.2026). Being sent a notification is a matter of
    RIGHTS today — `core/notification_kinds.py` names the Permission each kind
    is offered to — and of nothing else, which is correct about eligibility and
    silent about preference. A foreman who wants the shift notices but not the
    draft reminders had no way to say so, so the loud kinds got muted at the
    phone and the important ones went quiet beside them.

    `mode` is the coarse switch: 'all', 'important' (the routine kinds stop,
    the important ones do not) or 'off'. `muted_kinds` is the fine adjustment
    on top of it. No row means «all» and nothing muted — the same shape
    `WorkerUiSettings` above uses, and the reason this table changed nothing
    the day it landed.

    The never-mutable kinds (2FA, a password change, the answer to your own
    request, a shift closed for you) are enforced where the preference is
    written and read rather than by a constraint here: that is a rule about
    what a kind IS. `muted_kinds` is unconstrained for the same reason a
    permission array is — a code retired next year must not make somebody's
    row unwritable.
    """

    __tablename__ = "worker_notification_prefs"

    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", ondelete="CASCADE", name="fk_worker_notification_prefs_worker_id"),
        primary_key=True,
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default=sa_text("'all'"))
    # Kind codes this person turned off one by one, on top of `mode`.
    muted_kinds: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default="{}", nullable=False
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "mode IN ('all', 'important', 'off')",
            name="ck_worker_notification_prefs_mode",
        ),
    )


class ExportSettings(Base):
    """When the day's reports are allowed onto Google Drive, in one row.

    Only the UPLOAD is switchable. The claim `closed → exported`, the merge,
    both workbooks and the `day_exports` row all still
    happen on a skipped day, because the hourly catch-up looks for shifts left
    at `closed` and would ship the day at 18:20 from whatever state it was in,
    and because the next correction of that date has to know which revision it
    is. What the plant asked for is a quiet folder, not a day off.

    Seven boolean columns and not a bitmask or an array: a weekday reads as its
    own name in every query, in `alembic check`, and on the screen. The plant is
    six days a week and Sunday is the one nobody wants a file for, which is one
    default away from what ships.

    `skip_upload_date` is a DATE and not a flag on purpose. The button reads
    «Пропустити сьогодні», and pressed on a Friday it must mean that Friday and
    nothing else — a boolean would need a job to clear it at midnight, and a
    job that fails leaves the plant silently not uploading for a week.
    """

    __tablename__ = "export_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_mon: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_tue: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_wed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_thu: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_fri: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_sat: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    upload_sun: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("true")
    )
    # NULL is the ordinary state: nothing is being skipped. A date in the past
    # is equally harmless — it simply stops matching — so nothing has to clean
    # this column up.
    skip_upload_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The last day of the pause, inclusive («К-N1», owner 11.09.2026: a pause
    # of several days in one press). The pair is a closed range and «skip
    # today» is both set to today. NULL beside a start reads as that one day,
    # which is what every row written before this column meant. An end needs a
    # start and may not precede it: ck_export_settings_skip_range, message in
    # CONSTRAINT_MESSAGES. Backups do not read this row and are never paused.
    skip_upload_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_export_settings_singleton"),
        CheckConstraint(
            "skip_upload_until IS NULL OR "
            "(skip_upload_date IS NOT NULL AND skip_upload_until >= skip_upload_date)",
            name="ck_export_settings_skip_range",
        ),
    )


class RetentionWindow(Base):
    """How long the plant keeps one kind of record: a row per kind somebody chose.

    «Ш-5» (owner, 16.10.2026): «Зберігання даних» comes back as a choice per
    kind, with «Назавжди» a value a person can pick, for rank 5 and up only.
    The kinds themselves -- their labels, floors, ceilings, defaults and the
    predicate each one is purged by -- are the registry in
    `services/retention_windows.py`, not rows here.

    **No row is the kind's default; a row is somebody's choice**, with who and
    when. `days` NULL is «назавжди». The four business kinds default to
    forever, so they have no row until a person picks a window; the two
    technical ones were seeded by the migration with the 30 days the code ran
    on (`changed_by_id` NULL, «з міграції»).

    One CHECK, 1-3650 or NULL: the per-kind floors are the registry's, and the
    service refuses by kind with the kind's own sentence. No CHECK on `kind`:
    a row of a kind the registry no longer knows is ignored and named in the
    log, where a literal list would cost a migration per new kind.

    Replaces `retention_settings` («К-N5», 11.09.2026), dropped by the same
    migration that created this table.
    """

    __tablename__ = "retention_windows"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # SET NULL: the choice outlives the account that made it, and the journal
    # line under «Система» still names the person.
    changed_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "days IS NULL OR days BETWEEN 1 AND 3650", name="ck_retention_windows_days"
        ),
    )


class MergeSettings(Base):
    """How a day two foremen marked differently is settled, in one row.

    «Р-22» (owner #32, 20.09.2026). The rule lived in `core/timesheet.py` as
    code: the lowest figure paid, the most recently submitted reason carried.
    The owner fixed the order of the reasons -- «Лікарняний» before «Відпустка»
    before «Відгул» before «Прогул» -- and asked for both halves as a setting,
    so the director can turn the hours rule round without a deploy. Seeded by
    d9a4c7e2f318 with exactly that order and `lowest`, the rule the plant ran
    on that morning.

    `absence_order` is an array rather than four rank columns because the order
    is the fact: four integers would admit two reasons at one rank, and the
    CHECK below says the array holds the four codes once each, nothing else.
    The singleton shape `retention_settings` had until «Ш-5» dropped it.
    """

    __tablename__ = "merge_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # `lowest` pays the smaller claim (an absence beats any presence), `highest`
    # the larger one (any presence beats an absence).
    hours_rule: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=sa_text("'lowest'")
    )
    # The four absence codes, most important first.
    absence_order: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)),
        nullable=False,
        server_default=sa_text("ARRAY['sick','vacation','personal','truancy']::varchar(16)[]"),
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_merge_settings_singleton"),
        CheckConstraint("hours_rule IN ('lowest', 'highest')", name="ck_merge_settings_hours_rule"),
        CheckConstraint(
            "cardinality(absence_order) = 4 AND absence_order @> "
            "ARRAY['sick','vacation','personal','truancy']::varchar(16)[]",
            name="ck_merge_settings_absence_order",
        ),
    )


class TraineePromotion(Base):
    """A trial period that has ended, and what was decided about it.

    Written by the nightly job (`services/trainee_promotions.py`) when somebody
    reaches five different days of at least an hour each, and closed either by
    the same job — when the post has exactly one end, «Стажер зварник» into a
    welder — or by a foreman choosing on the tablet.

    Not a log. The journal already records the post change; what this table
    adds is the gap between the rule being satisfied and a person deciding,
    which is the gap the plant pays a trainee rate across. An open row is a
    question on somebody's screen, and it stops being one the moment anybody
    answers it — the first foreman to resolve closes it for all of them.
    """

    __tablename__ = "trainee_promotions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # SET NULL with the name beside it, like every other actor column here:
    # deleting a card must not erase the record that a trial period ended.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    worker_name: Mapped[str] = mapped_column(String, nullable=False)
    # The trial post as it was on the day, not as the dictionary reads now.
    spec_code: Mapped[str] = mapped_column(String, nullable=False)
    qualifying_days: Mapped[int] = mapped_column(Integer, nullable=False)
    # The working day the fifth qualifying shift fell on, which is not when
    # this row was written: a night the server was down moves the second and
    # not the first.
    ended_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by_name: Mapped[str | None] = mapped_column(String, nullable=True)
    chosen_spec: Mapped[str | None] = mapped_column(String, nullable=True)
    # How the trial period ended: 'promoted' or 'failed' («К-N16», owner
    # 11.09.2026). Until this column a trial could only end in a post, so a
    # foreman who had watched somebody fail had no answer to give the tablet
    # and left the question open forever. Resolving as failed archives the
    # person with `archive_reason = 'internship_failed'`. NULL while the
    # question is open; message in CONSTRAINT_MESSAGES.
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # «Э-2»: the third answer, «Продовжити стажування». The row closes with
    # `outcome = 'extended'` and the next stage is counted after `ended_on`
    # against this many marked days instead of the post's `trainee_days`.
    extended_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extension_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        # Resolved means the name, the moment and the result; open means none
        # of them and no result either — a question nobody has answered cannot
        # already have one. The post is asked for only where there is a post to
        # name: a failed trial ends in none (d8f1a3c5e580 rewrote this rule for
        # «К-N16»; c4d8b1f7a293's version demanded `chosen_spec` of every
        # closed row). In the schema (invariant 9) because two different
        # writers close these rows, and a half-closed one is a person who is
        # neither promoted nor on anybody's list.
        # «Э-2» (a4c7e2f9b318): an extended row names no post either, and says
        # by how many days instead.
        CheckConstraint(
            "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL "
            "    AND outcome IS NULL) "
            "OR (resolved_at IS NOT NULL AND resolved_by_name IS NOT NULL "
            "    AND (outcome = 'failed' "
            "         OR (outcome = 'extended' AND extended_days IS NOT NULL) "
            "         OR chosen_spec IS NOT NULL))",
            name="ck_trainee_promotions_resolved",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('promoted', 'failed', 'extended')",
            name="ck_trainee_promotions_outcome",
        ),
        CheckConstraint(
            "extended_days IS NULL OR extended_days BETWEEN 1 AND 60",
            name="ck_trainee_promotions_extended_days",
        ),
        # Zero is allowed since «Э-3»: «Завершити стажування зараз» may open the
        # question on somebody with no marked day at all.
        CheckConstraint("qualifying_days >= 0", name="ck_trainee_promotions_days"),
        # One OPEN row per person, any number of closed ones — a rehire a year
        # later gets a second trial period. Partial, so the rule in the index
        # is exactly the rule; it is also what lets the nightly job insert with
        # ON CONFLICT DO NOTHING instead of select-then-insert (invariant 8).
        Index(
            "uq_trainee_promotions_open",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("resolved_at IS NULL"),
        ),
        # How the tablet reads the table: everything still open, oldest first.
        Index(
            "ix_trainee_promotions_open",
            "ended_on",
            postgresql_where=sa_text("resolved_at IS NULL"),
        ),
    )


class Payout(Base):
    """One act of paying somebody: a date, a pair of rates, and a total.

    The plant paid in cash and remembered in a notebook, so «за які дні вже заплатили»
    had no answer that two people agreed on (owner, 27.08.2026). The hours were
    never the missing part — `attendances` has held them all along,
    and the post held on each day too (`spec_code`, H-2). What was missing is
    the fact of payment.

    The rates are stored per payout rather than read back from the dictionary
    later, for the same reason `salary_report_runs` stores them: they are typed
    into a modal, they change, and a receipt that reprices itself when somebody
    edits a rate is not a receipt.
    """

    __tablename__ = "payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # SET NULL with the name beside it, as everywhere here: the payment
    # happened, and it keeps having happened after the card is deleted.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    worker_name: Mapped[str] = mapped_column(String(120), nullable=False)

    paid_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    paid_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    paid_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Numeric, never float: these two multiplied into the amounts below. NULL
    # on a receipt written since «Щ» -- its lines carry the rate each day was
    # priced with (`paid_days.rate_amount` / `rate_label`), and the header is
    # derived from them. An old receipt keeps its pair.
    rate_high: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    rate_low: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    # The sum of this payout's days, stored rather than derived: deleting a
    # worker nulls the day rows' worker_id but the receipt must still add up.
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # «Ш-6»: a void is a status, not a delete. «Скасувати виплату» stamps the
    # receipt and its days; the receipt stays listed as «Скасовано» and its
    # days return to the debt, because the debt reads live lines only.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    voided_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    days: Mapped[list["PaidDay"]] = relationship(
        "PaidDay", back_populates="payout", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="ck_payouts_total"),
        CheckConstraint(
            "(rate_high IS NULL AND rate_low IS NULL) OR (rate_high IS NOT NULL AND rate_low IS NOT NULL AND rate_high > 0 AND rate_low > 0)",
            name="ck_payouts_rates",
        ),
        # How the payments panel reads a person's history: newest first.
        Index("ix_payouts_worker_paid", "worker_id", "paid_at"),
    )


class PaidDay(Base):
    """One working day, settled — the row that makes a day stop being a debt.

    A day is unpaid because there is no row here for it, which is why this
    table is the whole feature: «неоплачений день» is not a column somebody can
    forget to flip, it is the absence of a receipt line.

    `hours` and `amount` are frozen at the moment of payment on purpose. The
    merge in `core/timesheet.py` can move afterwards — a director overrides a
    day in November that was paid in September — and what was handed over does
    not move with it. A correction is then visible as the difference, which is
    the only way it can be argued about.
    """

    __tablename__ = "paid_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # CASCADE, unlike every other FK here: a paid day without its payout is not
    # a historical fact, it is an orphan that makes a day look settled with no
    # receipt behind it.
    payout_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("payouts.id", ondelete="CASCADE"), nullable=False
    )
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    work_date: Mapped[date] = mapped_column(Date, nullable=False)

    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    # The post the day was priced at, kept for the receipt: «8 год паяльщиком»
    # answers a question about the amount that the amount alone cannot.
    spec_code: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # The hourly amount and the rate's name this line was priced with («Щ»):
    # «Висока», «Звичайна», «особиста», «вручну» or any later rate's name, as
    # it read that day. NULL on every line paid before «Щ».
    rate_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    rate_label: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # The payout's `voided_at`, stamped with it («Ш-6»). On this table as well
    # because the unique index below needs it here.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payout: Mapped["Payout"] = relationship("Payout", back_populates="days")

    __table_args__ = (
        # The rule the whole feature rests on, in the schema (invariant 9): a
        # day is paid once. Two people pressing «Оплатити зараз» on the same
        # person at the same moment is exactly how it would otherwise be paid
        # twice, and the loser gets «Цей день уже оплачено» by name.
        #
        # A deleted worker's rows all go worker_id NULL and stop conflicting
        # with each other, which is correct: they are receipts for somebody who
        # no longer has days to pay.
        #
        # Partial since «Ш-6»: a voided line stays as history and must not stop
        # the same day being paid again. `pay_days` names this index in its
        # ON CONFLICT (`index_elements` + `index_where`).
        Index(
            "uq_paid_days_worker_date_live",
            "worker_id",
            "work_date",
            unique=True,
            postgresql_where=sa_text("voided_at IS NULL"),
        ),
        # Mirror e5a3c92d17b8 so `alembic check` stays quiet.
        Index("ix_paid_days_worker_date", "worker_id", "work_date"),
        Index("ix_paid_days_date", "work_date"),
        Index("ix_paid_days_payout", "payout_id"),
        CheckConstraint("hours > 0", name="ck_paid_days_hours"),
        CheckConstraint("amount >= 0", name="ck_paid_days_amount"),
    )


class NormBalanceReset(Base):
    """«Скинути баланс з дати…»: the norm balance counts again from a date («КЯ-12», 30.10.2026).

    The owner (29.10.2026):
    «нужно будет добавить возможность убрать, очистить, сбросить баланс».
    Until this only a payout closed a person's balance
    (`services/norm_balance.py`), so a debt after a bad fortnight followed the
    person to pay day. A reset is a dated row, never an edit: the person's row
    with the latest `at` whose `reset_from` is on or before the range's end
    decides, and the days before `reset_from` stay listed, marked
    «до скидання» and not counted, exactly as a paid day is. A wrong reset is
    undone by a newer one with an earlier date; nothing here is ever deleted
    (the «Ш» rule).

    `worker_id` and `by_id` are SET NULL with `by_name` frozen, the journal's
    convention and `paid_days.worker_id`'s. The reason is required
    (`ck_norm_balance_resets_reason`, three characters at least), and the date
    is tomorrow at the latest (`ck_norm_balance_resets_from`): «з завтра» is the
    natural use, further ahead is a figure nobody can read yet.
    """

    __tablename__ = "norm_balance_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_norm_balance_resets_worker", ondelete="SET NULL"),
        nullable=True,
    )
    reset_from: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_norm_balance_resets_by", ondelete="SET NULL"),
        nullable=True,
    )
    by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("char_length(btrim(reason)) >= 3", name="ck_norm_balance_resets_reason"),
        CheckConstraint(
            "reset_from <= (timezone('Europe/Kyiv', at))::date + 1",
            name="ck_norm_balance_resets_from",
        ),
        # Everybody's latest reset is read per request: by person, then time.
        Index("ix_norm_balance_resets_worker_at", "worker_id", "at"),
    )


class PremiumPayout(Base):
    """One premium for exceeding the norm, handed over («ПР-1», 07.11.2026, «В-100»).

    The owner's formula: a day's premium is (the day's percent − 100) × the
    day's pay × 1,3 — netted over a payout period («В-101», answer a): Σ Δ of the
    period's days, paid × the coefficient when Σ Δ > 0 and the period's
    money-weighted percent is above «Премія від». `services/premium.py` is the
    one place that computes it; this row is what was handed over, with the
    coefficient and the period's percent frozen, the amount quantized once.

    The period is fixed, not chosen: it starts the day after the person's last
    live receipt (or at «Премія діє з», or at a norm-balance reset), and the
    accountant picks only its last day. A void is a status, never a delete:
    the receipt stays listed with who voided it and why, its days are released
    (`premium_paid_days.void`), and the next receipt may cover them again.

    `worker_id` is RESTRICT: people are archive-only (the «Ш» rule), and a
    premium without its person is a receipt nobody can read.
    """

    __tablename__ = "premium_payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_premium_payouts_worker", ondelete="RESTRICT"),
        nullable=False,
    )
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    # Σ Δ over the period's days, quantized once (the exact sum is the one
    # multiplied by the coefficient).
    base_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    coefficient: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # The period's money-weighted percent, rounded half-up to one decimal.
    percent: Mapped[Decimal] = mapped_column(Numeric(6, 1), nullable=False)
    days_count: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_premium_payouts_paid_by", ondelete="SET NULL"),
        nullable=True,
    )
    paid_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_premium_payouts_voided_by", ondelete="SET NULL"),
        nullable=True,
    )
    void_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    days: Mapped[list["PremiumPaidDay"]] = relationship(
        "PremiumPaidDay", back_populates="payout", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("date_to >= date_from", name="ck_premium_payouts_dates"),
        CheckConstraint("amount >= 0", name="ck_premium_payouts_amount"),
        CheckConstraint("coefficient BETWEEN 1.00 AND 3.00", name="ck_premium_payouts_coefficient"),
        CheckConstraint("days_count > 0", name="ck_premium_payouts_days"),
        # A void carries its reason, three characters at least; a live receipt
        # carries none.
        CheckConstraint(
            "(voided_at IS NULL AND void_reason IS NULL) OR "
            "(voided_at IS NOT NULL AND void_reason IS NOT NULL "
            "AND char_length(btrim(void_reason)) >= 3)",
            name="ck_premium_payouts_void",
        ),
        # The person page reads a person's receipts newest first; the workbook
        # reads the receipts paid in a period.
        Index("ix_premium_payouts_worker_paid", "worker_id", "paid_at"),
        Index("ix_premium_payouts_paid_at", "paid_at"),
    )


class PremiumPaidDay(Base):
    """One day a premium receipt settled, with what it was priced at («ПР-1»).

    The day's percent (NULL on a debit-only day, «КЯ-5b»), its hours and the
    hourly rate in force that day, and its Δ in hryvnia — frozen, so a rate or
    a correction afterwards moves nothing already handed over. `void` mirrors
    the receipt's void in the same transaction: the partial unique index needs
    it here, and the norm balance («КЯ-5») reads these lines alone to know
    which days are paid.
    """

    __tablename__ = "premium_paid_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # CASCADE: a paid day without its receipt makes a day look settled with no
    # receipt behind it.
    payout_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("premium_payouts.id", name="fk_premium_paid_days_payout", ondelete="CASCADE"),
        nullable=False,
    )
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_premium_paid_days_worker", ondelete="RESTRICT"),
        nullable=False,
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 1), nullable=True)
    hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    rate_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    # The day's Δ as a person reads it, rounded per day; the receipt's
    # `base_amount` is the exact sum rounded once, so the two may differ by a
    # kopiyka a day.
    delta_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    void: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_text("false"), nullable=False
    )

    payout: Mapped["PremiumPayout"] = relationship("PremiumPayout", back_populates="days")

    __table_args__ = (
        CheckConstraint("hours >= 0", name="ck_premium_paid_days_hours"),
        CheckConstraint("rate_amount > 0", name="ck_premium_paid_days_rate"),
        # A day is paid by one live premium receipt. Two people pressing
        # «Виплатити премію» at the same second is how it would otherwise be
        # paid twice; the loser is told «Цей день уже оплачено премією».
        Index(
            "uq_premium_paid_days_worker_day_live",
            "worker_id",
            "day",
            unique=True,
            postgresql_where=sa_text("NOT void"),
        ),
        Index("ix_premium_paid_days_payout", "payout_id"),
    )


# The two tasks a battery card keeps a norm for -- `core.norms.NORM_TASKS`,
# spelled out here because the model may not import a service. The CHECK below
# and `services/battery_norms.TASK_COLUMN` hold the same set. Assembly and
# testing have none since «У-5b» (13.11.2026, the owner's word).
BATTERY_NORM_TASKS = ("welding", "soldering")


class BatteryNorm(Base):
    """A battery card's norm for one task, from a date («КЯ-18», 31.10.2026).

    The owner on card «В-47» (31.10.2026) asked for a norm change to be
    recorded independently of the days already worked. Until this
    the four norms were columns of `battery_configs` with no history, so a
    norm typed today re-priced every unpaid day back to the last reset and
    every past day's percent on the board and the timeline.

    The norm in force on a day is decided by `services/battery_norms.py` and
    nowhere else, by «Щ»'s rule («КЯ-18b»): the row with the greatest
    `valid_from` not after that day, or the earliest when the day precedes
    them all. The card's columns (`norm`, `norm_weld`) stay as the cache of
    today's value, recomputed from the rows in the same transaction as every
    write. Two tasks only since «У-5b» (13.11.2026): welding and soldering.

    `norm` NULL is «не задана» from that date -- a welding norm cleared on the
    card. `valid_from` is never in the future
    (`ck_battery_norms_valid_from`, read from the row's own `set_at` as
    `ck_norm_balance_resets_from` is); a past date is an explicit correction.
    One row per card, task and date: a second write for the same day replaces
    it (`uq_battery_norms_from`, `ON CONFLICT DO UPDATE`). Nothing here is ever
    deleted (the «Ш» rule), except with a card nothing was recorded against
    (`director_batteries.delete_battery_config` names them).
    """

    __tablename__ = "battery_norms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    battery_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("battery_configs.id", name="fk_battery_norms_battery", ondelete="RESTRICT"),
        nullable=False,
    )
    task: Mapped[str] = mapped_column(String(16), nullable=False)
    norm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    set_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_battery_norms_set_by", ondelete="SET NULL"),
        nullable=True,
    )
    set_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "task IN ('welding', 'soldering')",
            name="ck_battery_norms_task",
        ),
        CheckConstraint("norm IS NULL OR norm > 0", name="ck_battery_norms_norm"),
        # The soldering norm is NOT NULL on the card, so it is never «не задана».
        CheckConstraint(
            "task <> 'soldering' OR norm IS NOT NULL", name="ck_battery_norms_soldering"
        ),
        CheckConstraint(
            "valid_from <= (timezone('Europe/Kyiv', set_at))::date",
            name="ck_battery_norms_valid_from",
        ),
        # The index every read uses: a card's task, then its dates.
        UniqueConstraint("battery_id", "task", "valid_from", name="uq_battery_norms_from"),
    )


class WorkerRequest(Base):
    """A worker's own ask, from the phone: pay me, raise me, or this day is wrong.

    The cabinet's «Оплата» tab (owner, 03.09.2026) has three buttons and each
    one lands here. A row is a worklist entry for the office, not a
    transaction: resolving it changes nothing by itself — the money moves in
    «Оплати», a wrong day is corrected in the dossier — the row records what
    was asked and what the office answered, so «я ж просив» has a date on it.

    `kind` and `status` are English codes (the program's global rule); every
    Ukrainian word a person reads is the frontend's. `message` is the worker's
    own words and rides along verbatim.

    One open payout or raise ask per person, one open dispute per day — partial
    uniques, because the second tap of an impatient thumb must land on
    «у вас вже є відкритий запит», not on a second row for the office to
    answer twice.

    «ЗК-1» (P-180, 06.12.2026): three kinds more, written from «Мій профіль» —
    `pay` (a pay question in the person's own words), `other` and `bug`. They
    carry up to 2 000 characters, are never unique (two bugs are two rows),
    are read by right (`worker_requests.KIND_RIGHT`), carry a «Прочитано»
    stamp, may be handed between the three parts, and close only with words.
    A bug also carries the `context` the phone showed the person before they
    sent it. Files hang off `WorkerRequestFile`, on a volume, not in the dump.
    """

    __tablename__ = "worker_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)

    # SET NULL with the name beside it, like the payouts above: the ask
    # happened, and the office's answer to it stays readable after the card
    # is gone.
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True
    )
    worker_name: Mapped[str] = mapped_column(String(120), nullable=False)

    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    # The disputed day. Only a dispute has one — the CHECK below makes the
    # pairing structural rather than a service-layer habit.
    work_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # «ЗК-1»: the author's post when they wrote, as the office reads it under
    # the name; the post may change later, the letter was written from this one.
    worker_post: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # «ЗК-1» D10: what the program sent with a bug report — the version, the
    # page, the browser, the screen, online or not, the table. Never a name, a
    # token or a cookie; the keys are filtered on the server.
    context: Mapped[Any | None] = mapped_column(JSONB, nullable=True)

    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolution_comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # «ЗК-1» D8: set once, when a reader with the row's right first opens it.
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    seen_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # «ЗК-1» D4: the last hand-over between the three parts — who passed it on,
    # when, and from which part. The office person, never the author.
    handed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handed_by_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    handed_from: Mapped[str | None] = mapped_column(String(10), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('payout', 'raise', 'dispute', 'pay', 'other', 'bug')",
            name="ck_worker_requests_kind",
        ),
        # «ЗК-1»: the three written kinds are nothing without their words.
        CheckConstraint(
            "kind NOT IN ('pay', 'other', 'bug') OR message IS NOT NULL",
            name="ck_worker_requests_message",
        ),
        # «ЗК-1» D8: an answer to a written kind is words, not a click.
        CheckConstraint(
            "status = 'open' OR kind NOT IN ('pay', 'other', 'bug') "
            "OR resolution_comment IS NOT NULL",
            name="ck_worker_requests_answer_words",
        ),
        CheckConstraint(
            "(seen_at IS NULL) = (seen_by_name IS NULL)",
            name="ck_worker_requests_seen",
        ),
        CheckConstraint(
            "(handed_at IS NULL AND handed_by_name IS NULL AND handed_from IS NULL) "
            "OR (handed_at IS NOT NULL AND handed_by_name IS NOT NULL "
            "    AND handed_from IN ('pay', 'other', 'bug') AND kind IN ('pay', 'other', 'bug'))",
            name="ck_worker_requests_handed",
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'declined')",
            name="ck_worker_requests_status",
        ),
        # A dispute names its day; a payout or raise request must not — there
        # is nothing a date would mean on those.
        CheckConstraint(
            "(kind = 'dispute') = (work_date IS NOT NULL)",
            name="ck_worker_requests_dispute_date",
        ),
        # Open means unsigned; closed means signed and stamped. Two writers
        # close these rows (resolve and decline), and a half-closed row is an
        # ask nobody can tell was answered (invariant 9).
        CheckConstraint(
            "(status = 'open' AND resolved_at IS NULL AND resolved_by_name IS NULL) "
            "OR (status <> 'open' AND resolved_at IS NOT NULL "
            "    AND resolved_by_name IS NOT NULL)",
            name="ck_worker_requests_resolved",
        ),
        Index(
            "uq_worker_requests_open_kind",
            "worker_id",
            "kind",
            unique=True,
            postgresql_where=sa_text("status = 'open' AND kind IN ('payout', 'raise')"),
        ),
        Index(
            "uq_worker_requests_open_dispute",
            "worker_id",
            "work_date",
            unique=True,
            postgresql_where=sa_text("status = 'open' AND kind = 'dispute'"),
        ),
        # The cabinet reads one person's asks newest-first.
        Index("ix_worker_requests_worker_created", "worker_id", "created_at"),
        # The office reads the open worklist, oldest ask first. Partial: the
        # closed majority has no business in it.
        Index(
            "ix_worker_requests_open",
            "created_at",
            postgresql_where=sa_text("status = 'open'"),
        ),
    )


class WorkerRequestFile(Base):
    """A photo or a video hung on a worker's request («ЗК-1», P-180 D5).

    The bytes are NOT here: they live on the `request_media` volume at
    `storage_path` (`<request id>/<uuid>.<ext>`), so the nightly dump does not
    carry a single video and the copies on Drive do not grow with them. The
    price is said in docs/backups.md: a dead disk loses the files, while the
    words and the answers survive in the database. Nothing deletes a row or a
    file (rule «Ш»).

    `content_type` is one of three, from the allowlist the upload checked by
    magic bytes — never what the browser claimed.
    """

    __tablename__ = "worker_request_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "worker_requests.id", ondelete="CASCADE", name="fk_worker_request_files_request_id"
        ),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    content_type: Mapped[str] = mapped_column(String(40), nullable=False)
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(200), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_by_name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('photo', 'video')", name="ck_worker_request_files_kind"),
        CheckConstraint(
            "(kind = 'photo' AND content_type = 'image/webp') "
            "OR (kind = 'video' AND content_type IN ('video/mp4', 'video/webm'))",
            name="ck_worker_request_files_type",
        ),
        CheckConstraint("byte_count > 0", name="ck_worker_request_files_bytes"),
        UniqueConstraint("storage_path", name="uq_worker_request_files_path"),
        Index("ix_worker_request_files_request", "request_id"),
    )


class VoicePreview(Base):
    """One voice saying one fixed sentence, kept so it is only ever bought once.

    Choosing the house voice used to be choosing from a list of names. There
    are dozens on the account, several of them plausible Ukrainian women, and
    the only way to hear one was to make it the house voice and re-record a
    slot — which costs a call and changes what the workshop hears.

    The sentence is fixed and lives in `audio_pipeline.PREVIEW_TEXT`, which is
    why `voice_id` alone is the primary key: the row IS «this voice reading
    that line». Change the sentence and every cached preview becomes a lie
    about itself, so do not — the text a person is choosing a voice for is
    their own, and a longer sample would only make the list slower to audition.

    The bytes go through the same loudness normalisation as an announcement, so
    a voice that sounds right in the preview sounds right on the wall.
    """

    __tablename__ = "voice_previews"

    voice_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # The voice's name at the moment it was auditioned, for the log line only:
    # ElevenLabs lets an account rename a voice, and the id is the identity.
    voice_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    audio: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class HikPerson(Base):
    """One person as the Hik-Connect portal knows them, and the state of the mirror.

    «ХК-1» (the owner, 17.10.2026). The door's face terminal is run from the
    Hikvision cloud portal, and every hire and leaver used to be typed in there by
    hand -- so a dismissed worker kept the door until somebody remembered. The
    reconciler (`services/hik_sync.py`) now walks the staff against the portal
    every ten minutes and after every HR save, and this row is what it remembers
    between walks.

    `hik_person_id` is the platform's own id of the person and the row's
    identity in the portal (amendment B, 17.10.2026): the API may not let the
    caller set the code, and the platform's id is what every later call names.
    `hik_code` is the portal's «Идентификатор» beside it, settable at creation
    and never after: `E` + `workers.id` zero-padded (`core/hik_codes.code_for`)
    when the ERP or the Excel bridge sets it, whatever the platform generated
    otherwise, NULL when the portal keeps none -- so both are nullable and both
    UNIQUE. A person somebody typed into the portal before the ERP
    (`Prs0000002`) keeps their code and their enrolled face when HR links them;
    the row then carries the worker and the portal's ids side by side. That
    mapping lives here and is never parsed back out of a name.

    `worker_id` is NULL for a portal person the ERP does not know (`foreign`, or
    `ignored` once the owner said so) and UNIQUE otherwise: one person, one
    record in the portal. No cascade, because people are never deleted («Ш-3») --
    and an archived person keeps this row: the owner's fork of 17.10.2026 is that
    the portal record and the face stay, only the access goes (`revoked`).

    The rest is what the next walk needs to decide without asking the portal
    twice: the name and the photo version last written (a face enrolled at the
    terminal is never overwritten by an unchanged ERP photo), the level granted,
    and the retry ladder for a refusal -- `attempts`, `next_attempt_at`, and the
    portal's own sentence in `last_error`, which is what the card shows.
    """

    __tablename__ = "hik_persons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_hik_persons_worker"), nullable=True
    )
    hik_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # The platform's own id: the identity every lookup tries first.
    hik_person_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    # «Прізвище Ім'я» as last written, or the portal's name for a foreign row.
    synced_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # The `worker_photos.version` the portal's face stands for; NULL means none.
    face_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Whether the portal reports a face; NULL when its API cannot say.
    face_seen: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    access_level_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # How the door was taken away, so the restore undoes that and not another
    # way: the effective period, the move to «Архів», or the person's own level.
    revoked_via: Mapped[str | None] = mapped_column(String(16), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("worker_id", name="uq_hik_persons_worker"),
        UniqueConstraint("hik_code", name="uq_hik_persons_code"),
        UniqueConstraint("hik_person_id", name="uq_hik_persons_person_id"),
        CheckConstraint(
            "status IN ('pending', 'active', 'revoked', 'failed', 'foreign', 'ignored', 'absent')",
            name="ck_hik_persons_status",
        ),
        CheckConstraint(
            "revoked_via IS NULL OR revoked_via IN ('validity', 'department', 'level')",
            name="ck_hik_persons_revoked_via",
        ),
        Index("ix_hik_persons_status", "status"),
    )


class HikSettings(Base):
    """The Hik-Connect switch, and where in the portal everybody goes, in one row.

    «ХК-1». The department and the access level are picks from a live list in the
    portal, not configuration: they are ids the portal hands out, read on the card
    with «Оновити з Hik», and an `.env` value would recreate Postgres on every
    change (one env_file for db, backend and bot). The keys themselves stay in
    `.env` -- a secret has no business in a row a backup carries off-site.

    Until `access_level_id` is set the reconciler adds nobody: a person in the
    portal without a level cannot open the door, so adding them would be a «done»
    that is not. `archive_department_*` is the department without access an
    archived person is moved to when the portal has no effective period
    (amendment D: the level sits on the root department, so unassigning a
    person's own level takes nothing away); the owner creates it by hand and
    picks it on the card. The ten-minute interval is a constant, not a column. Not seeded:
    a database without the row reads «вимкнено» (`services/hik_settings.py`).
    """

    __tablename__ = "hik_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    department_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    access_level_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    access_level_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    archive_department_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    archive_department_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # «ХК-6»: the door-event poll's watermark -- the newest event ingested minus
    # ten minutes of overlap (the natural key makes the overlap free).
    events_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (CheckConstraint("id = 1", name="ck_hik_settings_singleton"),)


class DoorEvent(Base):
    """One access event at the door, as the portal gave it to us («ХК-6», «Прохідна»).

    The owner, 18.10.2026: the time a person scanned in and the time they left
    must live on our server. Three doors fill this table -- the portal's webhook,
    the poll and the import of a portal export (`source`) -- and nothing in the
    application deletes a row: a door event is history («Ш»).

    `(source, external_id)` is the natural key (the partial unique index
    `uq_door_events_source_external`): every insert is ON CONFLICT DO NOTHING,
    so the portal's retries and a file imported twice add nothing. `worker_id`
    is NULL until the person is known; `door_ingest.relink_door_events` fills
    it from `hik_persons`. `parsed` is false for a record the parser could not
    read -- stored and counted, never part of a day's time. `payload` is the raw
    record with every image field stripped (`core/door_events.strip_images`).
    """

    __tablename__ = "door_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hik_person_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    worker_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_door_events_worker"), nullable=True
    )
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    direction: Mapped[str] = mapped_column(String(8), nullable=False, server_default="unknown")
    event_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    verify_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    parsed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "source IN ('webhook', 'poll', 'import', 'manual')", name="ck_door_events_source"
        ),
        CheckConstraint("direction IN ('in', 'out', 'unknown')", name="ck_door_events_direction"),
        CheckConstraint(
            "payload IS NULL OR octet_length(payload::text) <= 4096",
            name="ck_door_events_payload_size",
        ),
        Index(
            "uq_door_events_source_external",
            "source",
            "external_id",
            unique=True,
            postgresql_where=sa_text("external_id IS NOT NULL"),
        ),
        Index("ix_door_events_worker_occurred", "worker_id", "occurred_at"),
        Index("ix_door_events_occurred", "occurred_at"),
        Index(
            "ix_door_events_unlinked",
            "hik_person_id",
            postgresql_where=sa_text("worker_id IS NULL"),
        ),
    )


class PresenceDay(Base):
    """One person's day at the plant, derived from the door's events («ХК-6»).

    Recomputed as a target (`services/presence.recompute_days`), never
    incremented: first in, last out, the span, the breaks in force that day that
    fall inside it, the net time. It stands beside the foreman's mark and never
    writes `attendances.hours` (decision D6).
    """

    __tablename__ = "presence_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_presence_days_worker"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    first_in: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_out: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    events_count: Mapped[int] = mapped_column(Integer, nullable=False)
    span_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    break_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    net_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("worker_id", "day", name="uq_presence_days_worker_day"),
        CheckConstraint(
            "status IN ('at_work', 'closed', 'no_exit')", name="ck_presence_days_status"
        ),
        Index("ix_presence_days_day", "day"),
    )


class WorkBreak(Base):
    """One of the plant's breaks, in force from a date («ХК-7», «Перерви на заводі»).

    Retired and added, never edited in place (decision D5): a past day's net time
    keeps the breaks that were in force on it. `days_mask` is one bit per
    weekday, Mon = 1 … Sun = 64; `deducted` says whether the break comes off the
    working time. Seeded by f4b7d2e9a516 with the six announced breaks.
    """

    __tablename__ = "work_breaks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    starts: Mapped[time] = mapped_column(Time, nullable=False)
    ends: Mapped[time] = mapped_column(Time, nullable=False)
    days_mask: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="127")
    deducted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    retired_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint("ends > starts", name="ck_work_breaks_span"),
        CheckConstraint("days_mask BETWEEN 1 AND 127", name="ck_work_breaks_days"),
        CheckConstraint(
            "retired_on IS NULL OR retired_on >= valid_from", name="ck_work_breaks_retired"
        ),
    )


# --------------------------------------------------------------------------
# «Доступи та офбординг» («И-5b», migration e3b7c9d2a614)
# --------------------------------------------------------------------------


class SharedAccess(Base):
    """One shared credential the plant has: a mailbox, a cabinet, a device, a key.

    The registry «Доступи» (decision 5, 23.10.2026). The ERP stores what a
    credential IS — its name, its kind, how it is closed to a leaver, who
    answers for it and the vault item it lives in — and never the secret
    itself: there is no column a password, token or key could be typed into.

    `owner_worker_id` is NOT NULL on purpose. The incident runbook's table had
    «-» in the holder column for most rows, and «a credential with no named
    holder is the one nobody rotates»; the schema now refuses that row.
    `rotation` says what closing it to a leaver means: `manual` — somebody
    changes the password (since «И-5f» the designed path for a shared mailbox:
    generated on the step, pasted by hand behind the console link);
    `api_google` — the Workspace API can («И-5c»; dark by decision «В-45», every
    such row re-labelled `manual` by c4e7a2d9f316);
    `retrieve` — a physical key or a device is taken back, not rotated. Never
    deleted («Ш»): `is_active` switches one off.
    """

    __tablename__ = "shared_accesses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    rotation: Mapped[str] = mapped_column(String(20), nullable=False)
    owner_worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_shared_accesses_owner"), nullable=False
    )
    # The item's name in the vault — where the secret lives, never the secret.
    vault_item_hint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # The Google account `api_google` rotates («И-5c», f7c2a9d4b815): the
    # mailbox's own address, required for that rotation and only name@domain.
    account_address: Mapped[str | None] = mapped_column(String(254), nullable=True)
    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Who changed the password last («И-5f», c4e7a2d9f316): «Пароль змінено» on
    # the leaver's step or «Відмічено» on the card. NULL before that revision.
    last_rotated_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_shared_accesses_rotated_by"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_text("true"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("name", name="uq_shared_accesses_name"),
        CheckConstraint("btrim(name) <> ''", name="ck_shared_accesses_name_not_blank"),
        CheckConstraint(
            "kind IN ('mailbox', 'service', 'device', 'key', 'site_account')",
            name="ck_shared_accesses_kind",
        ),
        CheckConstraint(
            "rotation IN ('api_google', 'manual', 'retrieve')",
            name="ck_shared_accesses_rotation",
        ),
        CheckConstraint(
            "rotation <> 'api_google' OR account_address IS NOT NULL",
            name="ck_shared_accesses_api_google_address",
        ),
        CheckConstraint(
            r"account_address IS NULL OR account_address ~ '^[^@\s]+@[^@\s]+$'",
            name="ck_shared_accesses_address_format",
        ),
    )


class SharedAccessHolder(Base):
    """One person holding one shared credential, from a moment until a moment.

    Open while `revoked_at` is NULL; at most one open row per person per access
    (`uq_shared_access_holder_open`). Closed, never deleted: «Закрити тримача»
    on the card, or the offboarding step for that access being completed.
    """

    __tablename__ = "shared_access_holders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    access_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("shared_accesses.id", name="fk_shared_access_holders_access"),
        nullable=False,
    )
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_shared_access_holders_worker"),
        nullable=False,
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    granted_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_shared_access_holders_granted_by"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at",
            name="ck_shared_access_holders_span",
        ),
        Index(
            "uq_shared_access_holder_open",
            "access_id",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("revoked_at IS NULL"),
        ),
        # What one person holds right now: the archive hook's question.
        Index(
            "ix_shared_access_holders_worker_open",
            "worker_id",
            postgresql_where=sa_text("revoked_at IS NULL"),
        ),
    )


class Offboarding(Base):
    """The checklist archiving one person left behind (decision 6).

    Written by `admin_archive.archive` in the archive's own transaction when the
    reason is `dismissed` or `internship_failed` — never for a duplicate card.
    `open` until every step is done or skipped; `cancelled` when the person is
    restored from the archive («скасовано — повернувся»). One open checklist per
    person at most (`uq_offboardings_open`). Never deleted («Ш»).
    """

    __tablename__ = "offboardings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workers.id", name="fk_offboardings_worker"), nullable=False
    )
    archived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="open", server_default="open"
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('open', 'done', 'cancelled')", name="ck_offboardings_status"),
        CheckConstraint("(status = 'open') = (closed_at IS NULL)", name="ck_offboardings_closed"),
        Index(
            "uq_offboardings_open",
            "worker_id",
            unique=True,
            postgresql_where=sa_text("status = 'open'"),
        ),
    )


class OffboardingStep(Base):
    """One line of a checklist: something to close, and the proof it was closed.

    `kind` names what the line is about. The in-app ones the archive already
    did (`sessions`, `badge`, `seat`) are written done with the archive's own
    time; `hik` is the door, open until the sync reads it revoked; `access` is
    one per shared credential the person held («Змінити пароль: …» due in 24 h,
    «Забрати: …» in 7 days for a `retrieve` one) and closes the holder row when
    completed; `vault` and `drive` are the two management steps.

    Completed by its assignee or by a MANAGE_ACCESSES holder: `done`, or
    `skipped` with a reason (`ck_offboarding_step_skip_note`). Never deleted.
    """

    __tablename__ = "offboarding_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    offboarding_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("offboardings.id", name="fk_offboarding_steps_offboarding"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    access_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("shared_accesses.id", name="fk_offboarding_steps_access"),
        nullable=True,
    )
    assignee_worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_offboarding_steps_assignee"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="open", server_default="open"
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    done_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_offboarding_steps_done_by"),
        nullable=True,
    )
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('sessions', 'badge', 'seat', 'hik', 'access', 'vault', 'drive', 'google')",
            name="ck_offboarding_steps_kind",
        ),
        CheckConstraint(
            "status IN ('open', 'done', 'skipped')", name="ck_offboarding_steps_status"
        ),
        CheckConstraint(
            "status <> 'skipped' OR (note IS NOT NULL AND btrim(note) <> '')",
            name="ck_offboarding_step_skip_note",
        ),
        CheckConstraint("(status = 'open') = (done_at IS NULL)", name="ck_offboarding_steps_done"),
        CheckConstraint(
            "(kind = 'access') = (access_id IS NOT NULL)", name="ck_offboarding_steps_access"
        ),
        Index("ix_offboarding_steps_offboarding", "offboarding_id"),
        # The 09:00 reminder reads the open steps by their due time.
        Index(
            "ix_offboarding_steps_open_due",
            "due_at",
            postgresql_where=sa_text("status = 'open'"),
        ),
    )


class WorkerRemoval(Base):
    """A card that is gone, and what went with it («ДЛ-1b», P-159 D8).

    Two acts remove a person's card, and only these two: the merge of a
    duplicate into the card that stays (`kind = 'merged'`) and the removal of
    a card typed by mistake that holds nothing a person did (`kind = 'empty'`)
    — `services/worker_merge.py`. A person with a history is never deleted
    (P-159 D12).

    `unique_code` is the payroll number this removal keeps out of circulation,
    unique here so it is never issued again
    (`auth_service.get_next_worker_code_async` skips it), and the number a
    typed lookup follows to the kept card (`services/removed_numbers.py`) —
    but only when no card at all holds it. NULL means the removal keeps no
    number: the card had none, or another card holds it (all four of
    18.11.2026 were held again by then). The number as it was is always in
    `plan["number"]`. `removed_worker_id` is a plain integer:
    the card it names no longer exists, and the four cards removed by hand on
    18.11.2026 were filed without it. `plan` is what the act did — the count
    per table, the rows kept aside, and the removed card's own columns without
    a single secret (no hash, no token, no chat id).
    """

    __tablename__ = "worker_removals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    removed_worker_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unique_code: Mapped[str | None] = mapped_column(String, nullable=True)
    full_name: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    kept_worker_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_removals_kept", ondelete="SET NULL"),
        nullable=True,
    )
    removed_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_removals_removed_by", ondelete="SET NULL"),
        nullable=True,
    )
    removed_by_name: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    removed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    plan: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa_text("'{}'::jsonb")
    )

    __table_args__ = (
        CheckConstraint("kind IN ('merged', 'empty')", name="ck_worker_removals_kind"),
        CheckConstraint(
            "unique_code IS NULL OR btrim(unique_code) <> ''", name="ck_worker_removals_code"
        ),
        # An empty card had no twin; a merged one names the card that stayed
        # until that card is itself gone (SET NULL).
        CheckConstraint(
            "kind = 'merged' OR kept_worker_id IS NULL", name="ck_worker_removals_kept"
        ),
        UniqueConstraint("unique_code", name="uq_worker_removals_code"),
        Index("ix_worker_removals_kept", "kept_worker_id"),
    )


class WorkerDistinctPair(Base):
    """Two cards somebody said are two people («ДЛ-1a» D5, the table «ДЛ-1b»).

    Written when a create or a rename goes past the similar-people warning
    with «Це інша людина» (`similar_people.record_distinct_pair`), so the
    standing list «Можливі дублі» (P-159 D9) does not raise the pair again.
    The smaller id first, so one pair is one row. A merge repoints the
    duplicate's pairs onto the kept card first (P-159 amendment 1, A5) and
    files the pair of the two cards themselves in the tombstone; an empty
    card removed takes its pairs with it (CASCADE).
    """

    __tablename__ = "worker_distinct_pairs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_a_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_distinct_pairs_a", ondelete="CASCADE"),
        nullable=False,
    )
    worker_b_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_distinct_pairs_b", ondelete="CASCADE"),
        nullable=False,
    )
    created_by_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_worker_distinct_pairs_created_by", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_name: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("worker_a_id < worker_b_id", name="ck_worker_distinct_pairs_order"),
        UniqueConstraint("worker_a_id", "worker_b_id", name="uq_worker_distinct_pairs"),
        Index("ix_worker_distinct_pairs_b", "worker_b_id"),
    )


# -- «ПМ-1a» (P-104a, 10.12.2026): the panel's assistant ----------------------
# The model ids and the levels of thought come from one table in the code
# (`core/assistant_models.py`, «ПМ-2e»); the CHECKs below are written from it.


class AssistantThread(Base):
    """One conversation with the panel's assistant, its owner's only («ПМ-1a» D8).

    Nobody else reads a thread — not the director, not the programmer: the
    routes filter by the cookie's person and answer 404 for anybody else's id.
    «Видалити розмову» sets `hidden_at`; the row and its messages stay until
    the purge job, which removes every thread whose last activity is older
    than «Зберігати розмови» — the owner's words of 11.11.2026, a named
    exception to batch «Ш» (nothing business is deleted): a conversation with
    a help desk is not a business record.
    """

    __tablename__ = "assistant_threads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("workers.id", name="fk_assistant_threads_worker_id", ondelete="CASCADE"),
        nullable=False,
    )
    # The first question, cut to fit; the list on the left reads it.
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # The last question or answer; the list sorts by it and the purge reads it.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("length(btrim(title)) > 0", name="ck_assistant_threads_title"),
        # The list on the left: one person's visible threads, newest first.
        Index(
            "ix_assistant_threads_worker_updated",
            "worker_id",
            "updated_at",
            postgresql_where=sa_text("hidden_at IS NULL"),
        ),
        # The purge reads every thread by age, hidden or not.
        Index("ix_assistant_threads_updated", "updated_at"),
    )


class AssistantMessage(Base):
    """A question or an answer in a thread («ПМ-1a» D8, D9).

    The POST writes the question (`role='user'`, `status='done'`) and an empty
    answer (`role='assistant'`, `status='pending'`) in one transaction and
    returns; a background task fills the answer, its token counts and the
    model, or marks it `failed` with a code the screen turns into a sentence.
    `reading` is the tool the task is running right now — the screen says
    «Читаю залишки складу…» from it while it polls.

    The text of a question is what the person typed, phone-shaped strings
    already refused (`services/assistant.py`); an answer is the model's text,
    rendered on the screen as safe text, never HTML.
    """

    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    thread_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "assistant_threads.id", name="fk_assistant_messages_thread_id", ondelete="CASCADE"
        ),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reading: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # «ПМ-2b» (P-195.4): «Де шукати» of a question («panel» | «web»), the
    # searches an answer made as the API's usage counted them, and the pages
    # its citations name, `[{title, url}]`, drawn as links under the answer.
    source: Mapped[str | None] = mapped_column(String(10), nullable=True)
    web_searches: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sources: Mapped[list[dict[str, str]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    # «ПМ-2e» (P-198 D2): the level of thought an answer was made with, beside
    # `model`, both written when the question is accepted and drawn under the
    # answer as «Opus 5.5 · високий». An answer from before «ПМ-2e» has none.
    effort: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # «ПМ-3» (P-214 A1, A3): the preset an answer was asked with, and its
    # price in dollars, written once when it is answered from the usage the
    # service reported, so a later price change never rewrites it.
    preset: Mapped[str | None] = mapped_column(String(12), nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_assistant_messages_role"),
        CheckConstraint(
            "status IN ('pending', 'done', 'failed')", name="ck_assistant_messages_status"
        ),
        # A question is written whole, with its words; only an answer waits.
        CheckConstraint(
            "role = 'assistant' OR (status = 'done' AND text IS NOT NULL "
            "AND length(btrim(text)) > 0 AND length(text) <= 2000)",
            name="ck_assistant_messages_question",
        ),
        # A finished answer has words; a failed one names why; a pending one
        # has neither yet.
        CheckConstraint(
            "role = 'user' "
            "OR (status = 'done' AND text IS NOT NULL AND error_code IS NULL "
            "    AND answered_at IS NOT NULL) "
            "OR (status = 'failed' AND error_code IS NOT NULL AND answered_at IS NOT NULL) "
            "OR (status = 'pending' AND error_code IS NULL AND answered_at IS NULL)",
            name="ck_assistant_messages_answer",
        ),
        CheckConstraint(
            "error_code IS NULL OR error_code IN ('no_key', 'unavailable', 'web_off')",
            name="ck_assistant_messages_error",
        ),
        # «ПМ-2b»: where a question asked the answer to look; a question's
        # field, NULL on every answer and on the questions asked before it.
        CheckConstraint(
            "source IS NULL OR (role = 'user' AND source IN ('panel', 'web'))",
            name="ck_assistant_messages_source",
        ),
        CheckConstraint("web_searches >= 0", name="ck_assistant_messages_web_searches"),
        # The pages an answer cites: a list of one to eight `{title, url}`.
        CheckConstraint(
            "sources IS NULL OR CASE WHEN jsonb_typeof(sources) = 'array' "
            "THEN jsonb_array_length(sources) BETWEEN 1 AND 8 ELSE false END",
            name="ck_assistant_messages_sources",
        ),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_read_tokens >= 0 AND cache_write_tokens >= 0",
            name="ck_assistant_messages_tokens",
        ),
        # «ПМ-2e»: the level of thought is an answer's, beside its model, and
        # one the table knows. `model` itself stays free: an answer from
        # before «ПМ-2e» holds whatever model the service reported.
        CheckConstraint(
            "effort IS NULL OR (role = 'assistant' AND model IS NOT NULL "
            f"AND effort IN ({ASSISTANT_LEVELS_SQL}))",
            name="ck_assistant_messages_effort",
        ),
        # «ПМ-3»: the preset and the price are an answer's.
        CheckConstraint(
            f"preset IS NULL OR (role = 'assistant' AND preset IN ({ASSISTANT_PRESETS_SQL}))",
            name="ck_assistant_messages_preset",
        ),
        CheckConstraint(
            "cost_usd IS NULL OR (role = 'assistant' AND cost_usd >= 0)",
            name="ck_assistant_messages_cost",
        ),
        Index("ix_assistant_messages_thread", "thread_id", "id"),
        # The composer's price lines read a preset's last answers.
        Index("ix_assistant_messages_preset", "preset", "id"),
        # The purge removes messages by age inside a thread that is still alive.
        Index("ix_assistant_messages_created", "created_at"),
    )


class AssistantUsageDay(Base):
    """The plant's assistant use for one Kyiv day («ПМ-1a» D7): the money guard.

    Questions asked and the token counts the API reported, summed with
    `INSERT … ON CONFLICT (day) DO UPDATE` (invariant 8). No person and no
    text, so the purge of conversations leaves it alone: «Система» reads the
    month from here and the budget is checked against it.
    """

    __tablename__ = "assistant_usage_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    questions: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    # «ПМ-2b»: the plant's internet searches that day; «Пошуків на день» is
    # checked against it before a question «В інтернеті» is stored.
    web_searches: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # «ПМ-3» (P-214 A5): the day's money, the sum of the answers finished that
    # day; the month's limit in dollars is read from here.
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False, server_default="0")

    __table_args__ = (
        CheckConstraint(
            "questions >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND cache_read_tokens >= 0 AND cache_write_tokens >= 0",
            name="ck_assistant_usage_days_counts",
        ),
        CheckConstraint("web_searches >= 0", name="ck_assistant_usage_days_web_searches"),
        CheckConstraint("cost_usd >= 0", name="ck_assistant_usage_days_cost"),
    )


class AssistantSettings(Base):
    """The assistant's five settings, one row («ПМ-1a» D6, D7, D8).

    Not seeded: a database without the row reads the defaults
    (`services/assistant_settings.py`), the same as `hik_settings`. The price
    per million tokens is empty until somebody types it — prices are not
    written into the code, so «Система» shows money only from a typed one.
    """

    __tablename__ = "assistant_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model: Mapped[str] = mapped_column(
        String(80), nullable=False, server_default="claude-sonnet-5-5"
    )
    questions_per_day: Mapped[int] = mapped_column(Integer, nullable=False, server_default="40")
    monthly_token_budget: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="2000000"
    )
    keep_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="90")
    price_per_million: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # «ПМ-2b» (P-195.5): the internet search ships off; when on, the whole
    # plant's searches a Kyiv day are capped, and a typed price per thousand
    # searches adds them to the money line.
    web_search_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    web_searches_per_day: Mapped[int] = mapped_column(Integer, nullable=False, server_default="30")
    price_per_thousand_searches: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 4), nullable=True
    )
    # «ПМ-2e» (P-198 D2): «Моделі для всіх», the models everybody may pick
    # besides the card's own (always allowed, so the default empty list means
    # only it), and «Найвищий рівень для всіх». A holder of `manage_assistant`
    # picks any pair of the table regardless.
    public_models: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)), default=list, server_default="{}", nullable=False
    )
    public_max_effort: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="medium"
    )
    # «ПМ-3» (P-214 A5): the month's limit in dollars, the hardest questions a
    # day per person, and the month (its first day) whose 80 % notice went.
    # `model`, `public_models`, `public_max_effort`, `monthly_token_budget`,
    # `price_per_million` and `price_per_thousand_searches` are no longer
    # written; they stay until the next migration, because the deploy swap
    # runs the old code on this schema.
    monthly_usd_limit: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="60"
    )
    hardest_per_day: Mapped[int] = mapped_column(Integer, nullable=False, server_default="10")
    warned_month: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_assistant_settings_singleton"),
        CheckConstraint(
            "web_searches_per_day BETWEEN 1 AND 500", name="ck_assistant_settings_web_searches"
        ),
        CheckConstraint(
            "price_per_thousand_searches IS NULL OR price_per_thousand_searches > 0",
            name="ck_assistant_settings_search_price",
        ),
        # «ПМ-3»: the shape of a model id; the list of ids is `assistant_models`.
        CheckConstraint(f"model ~ {ASSISTANT_MODEL_ID_SQL}", name="ck_assistant_settings_model"),
        CheckConstraint(
            "array_to_string(public_models, ',') ~ "
            "'^(claude-[a-z0-9.-]{1,60}(,claude-[a-z0-9.-]{1,60})*)?$'",
            name="ck_assistant_settings_public_models",
        ),
        CheckConstraint(
            "monthly_usd_limit BETWEEN 1 AND 100000", name="ck_assistant_settings_usd_limit"
        ),
        CheckConstraint("hardest_per_day BETWEEN 1 AND 1000", name="ck_assistant_settings_hardest"),
        CheckConstraint(
            f"public_max_effort IN ({ASSISTANT_LEVELS_SQL})",
            name="ck_assistant_settings_public_effort",
        ),
        CheckConstraint(
            "questions_per_day BETWEEN 1 AND 1000", name="ck_assistant_settings_questions"
        ),
        CheckConstraint(
            "monthly_token_budget BETWEEN 1000 AND 10000000000",
            name="ck_assistant_settings_budget",
        ),
        CheckConstraint("keep_days BETWEEN 1 AND 3650", name="ck_assistant_settings_keep_days"),
        CheckConstraint(
            "price_per_million IS NULL OR price_per_million > 0",
            name="ck_assistant_settings_price",
        ),
    )


class AssistantModel(Base):
    """A model the assistant's presets may run on, with its prices («ПМ-3», P-214 A4).

    A preset names a family («Інженерні рішення» = Opus); the family's row
    with `is_current` is the model id its questions go to, and the partial
    unique index keeps ONE current row per family. A newer id the daily check
    finds in the service's list is added here without prices and not current;
    «Система» shows it with the current model's prices prefilled, and
    «Перевірити і перейти» moves the family only after one trial request was
    answered (`services/assistant_catalog.py`). The prices are dollars per
    million tokens: input, output, a 5-minute cache write, a cache read.
    """

    __tablename__ = "assistant_models"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    family: Mapped[str] = mapped_column(String(10), nullable=False)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    price_input: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    price_output: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    price_cache_write: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    price_cache_read: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false")
    )
    # When the service released the model (the Models API's `created_at`).
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The last trial of «Перевірити і перейти», and why it was refused, if it was.
    trial_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trial_error: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        CheckConstraint(f"id ~ {ASSISTANT_MODEL_ID_SQL}", name="ck_assistant_models_id"),
        CheckConstraint(f"family IN ({ASSISTANT_FAMILIES_SQL})", name="ck_assistant_models_family"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_assistant_models_name"),
        # All four prices or none; a model without them cannot be current.
        CheckConstraint(
            "(price_input IS NULL AND price_output IS NULL "
            "AND price_cache_write IS NULL AND price_cache_read IS NULL) "
            "OR (price_input > 0 AND price_output > 0 "
            "AND price_cache_write >= 0 AND price_cache_read >= 0)",
            name="ck_assistant_models_prices",
        ),
        CheckConstraint(
            "NOT is_current OR price_input IS NOT NULL",
            name="ck_assistant_models_current_priced",
        ),
        Index(
            "uq_assistant_models_current_family",
            "family",
            unique=True,
            postgresql_where=sa_text("is_current"),
        ),
    )
