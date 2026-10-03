"""The table is a tablet: the printer on the network, the badge

Revision ID: a8d3f1c6e529
Revises: e5b8c2f7a931
Create Date: 2026-10-03

Batch «Т» (designed 27.09.2026), migration «Т-M». The plan gives it four
parts -- the badge, the table session, the tablet heartbeat and the network
printer -- in one file and one window. This revision carries the part built
first, «Т-3»; the others are added to this file in place while it is
unshipped, the «Р-M1» precedent. «Т-1», the badge, joined it on 03.10.2026,
and «Т-2b», the tablet heartbeat, the same night.

The network printer («Т-3»):

  * `printers.address` -- the IPv4 address of a printer that takes its bytes
    on TCP port 9100 (a Godex with Ethernet, the G500 UES the plant orders
    from now on). A tablet cannot drive a USB Godex -- Android's web view has
    no WebUSB -- so a printer at a tablet's table is on the network, and the
    server writes to it directly.
  * `ck_printers_transport` widens to `usb`, `agent`, `tcp`.
  * `ck_printers_tcp_address`: a `tcp` card has an address and no other card
    has one. An address on a USB card would be a value nobody reads, and a
    reader would take it for the machine's.
  * `uq_printers_address`: two cards on one address would send two tables'
    labels to one machine. The card refuses it with a sentence; the index is
    what holds when two people press «Додати» at once.

Which addresses a card may carry -- the plant's LAN only, never loopback,
link-local or public -- is decided on the card (`printer_admin_service`), not
here: the plant's ranges are a setting, and a CHECK cannot read one.

Adoption-shaped: an `address` column started by hand as text, with blanks and
an address typed onto a USB card, is trimmed, cut to 45 characters, emptied
where it means nothing, and printed, before the constraint.

The badge («Т-1»):

  * `worker_badges` -- one row per badge ever issued: the sha256 of the code
    on the sticker, who issued it, when it stopped working and why
    (`lost`, `reissued`, `archived`). `uq_worker_badges_open` keeps one badge
    in force per person; `ck_worker_badges_revoked_pair` keeps the time and
    the reason together.
  * `worker_sessions.station_code` -- the table a session was opened at by a
    PIN or a badge. Backfilled from the label «Стіл {code}» the PIN route has
    written since «З-5b», so the sessions opened before the deploy are table
    sessions too; a label whose tail is not a table code is left NULL.
  * The `badge` label kind, on the machine that prints the people sticker
    (the 30 x 20 roll), or the `people` card when no kind names one.

The table tablet («Т-2b»):

  * `station_tablets` -- one row per tablet that runs a station page, keyed
    by the id the page reports (Fully Kiosk's own, or one the page made and
    keeps in its storage): the table it shows, its model, the name people give
    it on «Пристрої», the battery, whether it charges and since when it does
    not, the browser it runs in, its address, and when it was last heard.
    `uq_station_tablets_device` makes a page's beat an upsert;
    `ck_station_tablets_battery` keeps the charge a percentage;
    `ck_station_tablets_unplugged_pair` keeps «не заряджається з» on a tablet
    that is unplugged. `offline_notified_at` makes «не на зв'язку» one message
    per silence, as `print_agents` has it.

Adoption-shaped: a table started by hand has its out-of-range charges, its
«since» on a charging tablet, its twins on one device id (the latest heard
stays) and its links to a table that is gone repaired and counted before the
constraints.

**The downgrade is honest.** A network printer has no shape below this
revision, so each one becomes a USB card on `MOCK` -- the row, its label kinds
and its table survive, and the print path refuses a run to it with the MOCK
sentence instead of losing paper in silence. The count is printed. The badges
go with their table: below this revision nothing reads them, and a badge
printed again after the upgrade is a new code.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8d3f1c6e529"
down_revision: str | None = "e5b8c2f7a931"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRINTERS = "printers"
CK_TRANSPORT = "ck_printers_transport"
CK_TCP_ADDRESS = "ck_printers_tcp_address"
UQ_ADDRESS = "uq_printers_address"
ADDRESS_LEN = 45

TRANSPORT_USB = "usb"
TRANSPORT_AGENT = "agent"
TRANSPORT_TCP = "tcp"

BADGES = "worker_badges"
CK_BADGE_REASON = "ck_worker_badges_revoked_reason"
CK_BADGE_PAIR = "ck_worker_badges_revoked_pair"
UQ_BADGE_HASH = "uq_worker_badges_token_hash"
UQ_BADGE_OPEN = "uq_worker_badges_open"
SESSIONS = "worker_sessions"
STATION_CODE_LEN = 16
# What `station_pin.STATION_SESSION_LABEL` writes, spelled out here.
STATION_LABEL_PREFIX = "Стіл "
BADGE_KIND = "badge"
TABLETS = "station_tablets"
UQ_TABLET_DEVICE = "uq_station_tablets_device"
FK_TABLET_WORKPLACE = "fk_station_tablets_workplace"
CK_TABLET_BATTERY = "ck_station_tablets_battery"
CK_TABLET_UNPLUGGED = "ck_station_tablets_unplugged_pair"
BADGE_KIND_LABEL = "Бейдж працівника"
PEOPLE = "people"


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _count(conn, sql: str) -> int:
    return int(conn.execute(sa.text(sql)).scalar_one())


def _changed(conn, sql: str) -> int:
    return int(conn.execute(sa.text(sql)).rowcount or 0)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    if _column_type(conn, PRINTERS, "address") is None:
        op.execute(f"ALTER TABLE {PRINTERS} ADD COLUMN address VARCHAR({ADDRESS_LEN})")
    else:
        # Started by hand: whatever type it was, it becomes the one this
        # revision names, trimmed and cut, and a blank is no address at all.
        op.execute(
            f"ALTER TABLE {PRINTERS} ALTER COLUMN address TYPE VARCHAR({ADDRESS_LEN}) "
            f"USING left(btrim(address::text), {ADDRESS_LEN})"
        )
        blank = _changed(
            conn, f"UPDATE {PRINTERS} SET address = NULL WHERE address IS NOT NULL AND address = ''"
        )
        print(f"[МІГРАЦІЯ] printers.address: порожніх адрес прибрано: {blank}")

    # A transport spelled with a capital or a space is the one the CHECK below
    # names; `d4f8b2c6e910` repaired the two older words, this one the third.
    spelled = _changed(
        conn,
        f"UPDATE {PRINTERS} SET transport = lower(btrim(transport)) "
        "WHERE transport <> lower(btrim(transport))",
    )
    print(f"[МІГРАЦІЯ] printers.transport: написання виправлено: {spelled}")

    # A network card typed by hand with no address cannot print anywhere: it
    # is read as the emulation it is, so the print path refuses it aloud.
    blind = _changed(
        conn,
        f"UPDATE {PRINTERS} SET transport = '{TRANSPORT_USB}', device_fallback = 'MOCK' "
        f"WHERE transport = '{TRANSPORT_TCP}' AND address IS NULL",
    )
    print(f"[МІГРАЦІЯ] Мережевих принтерів без адреси переведено в емуляцію: {blind}")

    stray = _changed(
        conn,
        f"UPDATE {PRINTERS} SET address = NULL "
        f"WHERE address IS NOT NULL AND transport <> '{TRANSPORT_TCP}'",
    )
    print(f"[МІГРАЦІЯ] Адрес на картках USB і агентів прибрано: {stray}")

    # Two network cards typed by hand on one address: the oldest keeps it,
    # the others are read as the emulation, the way a card without one is.
    twins = _changed(
        conn,
        f"UPDATE {PRINTERS} p SET transport = '{TRANSPORT_USB}', device_fallback = 'MOCK', "
        "address = NULL "
        f"WHERE p.transport = '{TRANSPORT_TCP}' AND EXISTS (SELECT 1 FROM {PRINTERS} q "
        "WHERE q.address = p.address AND q.id < p.id)",
    )
    print(f"[МІГРАЦІЯ] Мережевих принтерів на чужій адресі переведено в емуляцію: {twins}")

    op.execute(f"ALTER TABLE {PRINTERS} DROP CONSTRAINT IF EXISTS {CK_TRANSPORT}")
    op.execute(
        f"ALTER TABLE {PRINTERS} ADD CONSTRAINT {CK_TRANSPORT} "
        f"CHECK (transport IN ('{TRANSPORT_USB}', '{TRANSPORT_AGENT}', '{TRANSPORT_TCP}'))"
    )
    op.execute(f"ALTER TABLE {PRINTERS} DROP CONSTRAINT IF EXISTS {CK_TCP_ADDRESS}")
    op.execute(
        f"ALTER TABLE {PRINTERS} ADD CONSTRAINT {CK_TCP_ADDRESS} "
        f"CHECK ((transport = '{TRANSPORT_TCP}') = (address IS NOT NULL))"
    )
    op.execute(f"DROP INDEX IF EXISTS {UQ_ADDRESS}")
    op.execute(f"CREATE UNIQUE INDEX {UQ_ADDRESS} ON {PRINTERS} (address)")
    networked = _count(conn, f"SELECT count(*) FROM {PRINTERS} WHERE transport = '{TRANSPORT_TCP}'")
    print(f"[МІГРАЦІЯ] Мережевих принтерів (порт 9100): {networked}")

    _upgrade_badges(conn)
    _upgrade_tablets(conn)


def _upgrade_tablets(conn) -> None:
    """The table tablet's heartbeat row («Т-2b»)."""
    op.execute(
        f"CREATE TABLE IF NOT EXISTS {TABLETS} ("
        "id SERIAL PRIMARY KEY, "
        "device_id VARCHAR(64) NOT NULL, "
        "workplace_id INTEGER, "
        "model VARCHAR(80) NOT NULL DEFAULT '', "
        "label_uk VARCHAR(80) NOT NULL DEFAULT '', "
        "app VARCHAR(40) NOT NULL DEFAULT '', "
        "battery SMALLINT, "
        "plugged BOOLEAN, "
        "unplugged_since TIMESTAMPTZ, "
        "address VARCHAR(45), "
        "first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "offline_notified_at TIMESTAMPTZ)"
    )
    # A table started by hand. A charge outside 0..100 is a reading nobody can
    # trust, and the next beat brings a true one; «since» on a tablet that is
    # charging (or does not say) is a time with no event behind it; of two rows
    # for one device the one heard last is the tablet, the other its echo; and
    # a link to a table that is gone is a link to nothing.
    blind = _changed(
        conn,
        f"UPDATE {TABLETS} SET battery = NULL WHERE battery IS NOT NULL "
        "AND (battery < 0 OR battery > 100)",
    )
    unfounded = _changed(
        conn,
        f"UPDATE {TABLETS} SET unplugged_since = NULL "
        "WHERE unplugged_since IS NOT NULL AND plugged IS NOT FALSE",
    )
    twins = _changed(
        conn,
        f"DELETE FROM {TABLETS} t WHERE EXISTS (SELECT 1 FROM {TABLETS} n "
        "WHERE n.device_id = t.device_id AND (n.last_seen_at, n.id) > (t.last_seen_at, t.id))",
    )
    orphans = _changed(
        conn,
        f"UPDATE {TABLETS} t SET workplace_id = NULL WHERE workplace_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM workplaces w WHERE w.id = t.workplace_id)",
    )
    print(
        f"[МІГРАЦІЯ] station_tablets: заряд поза 0–100 прибрано {blind}, «не заряджається» "
        f"на заряджанні прибрано {unfounded}, двійників одного планшета прибрано {twins}, "
        f"посилань на неіснуючий стіл прибрано {orphans}"
    )
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {UQ_TABLET_DEVICE}")
    op.execute(f"ALTER TABLE {TABLETS} ADD CONSTRAINT {UQ_TABLET_DEVICE} UNIQUE (device_id)")
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {FK_TABLET_WORKPLACE}")
    op.execute(
        f"ALTER TABLE {TABLETS} ADD CONSTRAINT {FK_TABLET_WORKPLACE} FOREIGN KEY (workplace_id) "
        "REFERENCES workplaces(id) ON DELETE SET NULL"
    )
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_TABLET_BATTERY}")
    op.execute(
        f"ALTER TABLE {TABLETS} ADD CONSTRAINT {CK_TABLET_BATTERY} "
        "CHECK (battery IS NULL OR battery BETWEEN 0 AND 100)"
    )
    op.execute(f"ALTER TABLE {TABLETS} DROP CONSTRAINT IF EXISTS {CK_TABLET_UNPLUGGED}")
    op.execute(
        f"ALTER TABLE {TABLETS} ADD CONSTRAINT {CK_TABLET_UNPLUGGED} "
        "CHECK (unplugged_since IS NULL OR plugged IS FALSE)"
    )
    print(f"[МІГРАЦІЯ] Планшетів столів: {_count(conn, f'SELECT count(*) FROM {TABLETS}')}")


def _upgrade_badges(conn) -> None:
    """The badge («Т-1»): its table, the table session, its label kind."""
    op.execute(
        f"CREATE TABLE IF NOT EXISTS {BADGES} ("
        "id SERIAL PRIMARY KEY, "
        "worker_id INTEGER NOT NULL REFERENCES workers(id) ON DELETE CASCADE, "
        "token_hash VARCHAR(64) NOT NULL, "
        "issued_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "issued_by_name VARCHAR(120) NOT NULL DEFAULT '', "
        "revoked_at TIMESTAMPTZ, "
        "revoked_reason VARCHAR(16))"
    )
    # A table started by hand: a reason without a time gets the issue time, a
    # revoked badge with no reason (or a word the CHECK does not know) is read
    # as lost, and of two badges in force for one person the newest stays --
    # the older is the one a reissue would have revoked. The time comes first:
    # a badge revoked by hand with a word of its own («stolen») and no time is
    # revoked once it has one, and only then does its word meet the repair.
    untimed = _changed(
        conn,
        f"UPDATE {BADGES} SET revoked_at = issued_at "
        "WHERE revoked_at IS NULL AND revoked_reason IS NOT NULL",
    )
    unexplained = _changed(
        conn,
        f"UPDATE {BADGES} SET revoked_reason = 'lost' "
        "WHERE revoked_at IS NOT NULL AND (revoked_reason IS NULL "
        "OR revoked_reason NOT IN ('lost', 'reissued', 'archived'))",
    )
    doubled = _changed(
        conn,
        f"UPDATE {BADGES} b SET revoked_at = now(), revoked_reason = 'reissued' "
        f"WHERE b.revoked_at IS NULL AND EXISTS (SELECT 1 FROM {BADGES} n "
        "WHERE n.worker_id = b.worker_id AND n.revoked_at IS NULL AND n.id > b.id)",
    )
    print(
        f"[МІГРАЦІЯ] worker_badges: причин дописано {unexplained}, часу дописано {untimed}, "
        f"зайвих чинних бейджів погашено {doubled}"
    )
    op.execute(f"ALTER TABLE {BADGES} DROP CONSTRAINT IF EXISTS {CK_BADGE_REASON}")
    op.execute(
        f"ALTER TABLE {BADGES} ADD CONSTRAINT {CK_BADGE_REASON} CHECK (revoked_reason IS NULL "
        "OR revoked_reason IN ('lost', 'reissued', 'archived'))"
    )
    op.execute(f"ALTER TABLE {BADGES} DROP CONSTRAINT IF EXISTS {CK_BADGE_PAIR}")
    op.execute(
        f"ALTER TABLE {BADGES} ADD CONSTRAINT {CK_BADGE_PAIR} "
        "CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL))"
    )
    op.execute(f"ALTER TABLE {BADGES} DROP CONSTRAINT IF EXISTS {UQ_BADGE_HASH}")
    op.execute(f"ALTER TABLE {BADGES} ADD CONSTRAINT {UQ_BADGE_HASH} UNIQUE (token_hash)")
    op.execute(f"DROP INDEX IF EXISTS {UQ_BADGE_OPEN}")
    op.execute(
        f"CREATE UNIQUE INDEX {UQ_BADGE_OPEN} ON {BADGES} (worker_id) WHERE revoked_at IS NULL"
    )
    in_force = _count(conn, f"SELECT count(*) FROM {BADGES} WHERE revoked_at IS NULL")
    print(f"[МІГРАЦІЯ] Чинних бейджів: {in_force}")

    if _column_type(conn, SESSIONS, "station_code") is None:
        op.execute(f"ALTER TABLE {SESSIONS} ADD COLUMN station_code VARCHAR({STATION_CODE_LEN})")
    # The table code is the label's tail; a tail that is not one (too long, or
    # a character a code never carries) names no table and stays NULL.
    tabled = conn.execute(
        sa.text(
            f"UPDATE {SESSIONS} SET station_code = substr(device_label, :start) "
            "WHERE station_code IS NULL AND left(device_label, :width) = :prefix "
            "AND substr(device_label, :start) ~ '^[0-9a-z_]{1,16}$'"
        ),
        {
            "start": len(STATION_LABEL_PREFIX) + 1,
            "width": len(STATION_LABEL_PREFIX),
            "prefix": STATION_LABEL_PREFIX,
        },
    ).rowcount
    print(f"[МІГРАЦІЯ] Сесій стола (PIN) позначено кодом стола: {tabled or 0}")

    printer = conn.execute(
        sa.text(
            "SELECT coalesce((SELECT printer_code FROM label_kinds WHERE code = :people), "
            "(SELECT code FROM printers WHERE code = :people))"
        ),
        {"people": PEOPLE},
    ).scalar()
    if printer is None:
        print(
            f"[МІГРАЦІЯ] Принтера для «{BADGE_KIND_LABEL}» немає — бейдж друкуватиметься "
            "за вбудованою картою, щойно принтер з'явиться"
        )
        return
    added = conn.execute(
        sa.text(
            "INSERT INTO label_kinds (code, label_uk, printer_code, position) "
            "VALUES (:code, :label, :printer, "
            "(SELECT coalesce(max(position), 0) + 1 FROM label_kinds)) "
            "ON CONFLICT (code) DO NOTHING"
        ),
        {"code": BADGE_KIND, "label": BADGE_KIND_LABEL, "printer": printer},
    ).rowcount
    print(f"[МІГРАЦІЯ] Тип наклейки «{BADGE_KIND_LABEL}» → «{printer}»: додано {added or 0}")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    if _count(conn, f"SELECT count(*) FROM pg_tables WHERE tablename = '{TABLETS}'"):
        tablets = _count(conn, f"SELECT count(*) FROM {TABLETS}")
        print(f"[МІГРАЦІЯ] Планшетів прибрано разом із таблицею: {tablets}")
    op.execute(f"DROP TABLE IF EXISTS {TABLETS}")

    conn.execute(sa.text("DELETE FROM label_kinds WHERE code = :code"), {"code": BADGE_KIND})
    op.execute(f"ALTER TABLE {SESSIONS} DROP COLUMN IF EXISTS station_code")
    if _count(conn, f"SELECT count(*) FROM pg_tables WHERE tablename = '{BADGES}'"):
        badges = _count(conn, f"SELECT count(*) FROM {BADGES}")
        print(f"[МІГРАЦІЯ] Бейджів прибрано разом із таблицею: {badges}")
    op.execute(f"DROP TABLE IF EXISTS {BADGES}")

    op.execute(f"DROP INDEX IF EXISTS {UQ_ADDRESS}")
    op.execute(f"ALTER TABLE {PRINTERS} DROP CONSTRAINT IF EXISTS {CK_TCP_ADDRESS}")
    op.execute(f"ALTER TABLE {PRINTERS} DROP CONSTRAINT IF EXISTS {CK_TRANSPORT}")
    if _column_type(conn, PRINTERS, "address") is not None:
        demoted = _changed(
            conn,
            f"UPDATE {PRINTERS} SET transport = '{TRANSPORT_USB}', device_fallback = 'MOCK', "
            f"usb_serial = '' WHERE transport = '{TRANSPORT_TCP}'",
        )
        print(
            "[МІГРАЦІЯ] Мережевих принтерів переведено в емуляцію USB (друк на них "
            f"відмовить до повернення цієї версії): {demoted}"
        )
        op.execute(f"ALTER TABLE {PRINTERS} DROP COLUMN address")
    op.execute(
        f"ALTER TABLE {PRINTERS} ADD CONSTRAINT {CK_TRANSPORT} "
        f"CHECK (transport IN ('{TRANSPORT_USB}', '{TRANSPORT_AGENT}'))"
    )
