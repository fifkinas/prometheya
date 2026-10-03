"""The table is a tablet: the printer on the network

Revision ID: a8d3f1c6e529
Revises: e5b8c2f7a931
Create Date: 2026-10-03

Batch «Т» (designed 27.09.2026), migration «Т-M». The plan gives it four
parts -- the badge, the table session, the tablet heartbeat and the network
printer -- in one file and one window. This revision carries the part built
first, «Т-3»; the others are added to this file in place while it is
unshipped, the «Р-M1» precedent.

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

**The downgrade is honest.** A network printer has no shape below this
revision, so each one becomes a USB card on `MOCK` -- the row, its label kinds
and its table survive, and the print path refuses a run to it with the MOCK
sentence instead of losing paper in silence. The count is printed.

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


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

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
