"""«Оформлення» by date: `worker_employment_kinds` («Ж-9»)

Revision ID: f1c7a3e9b258
Revises: a4d8f2c6e913
Create Date: 2026-11-16

The owner, 16.11.2026: the attendance of a past day split by «Оформлення» —
official, unofficial, trainees — and combined at will. Decided on P-138 (D1,
D2), P-145 «Brief 2» and P-148 «P-138a».

The kind a person held on a day is read from a dated table, never from today's
card (92 changes in ten weeks: 02.11 alone would misfile four people of 108)
and never from journal text at download time. `worker_employment_kinds` has
the shape of `worker_pay_rates`: `worker_id` (CASCADE, indexed), `kind`
VARCHAR(20) NULL (NULL = «не вказано» from that date), `valid_from` DATE,
`set_at` / `set_by_id` (SET NULL) / `set_by_name`, `uq_worker_employment_kinds_from`
and `ck_worker_employment_kinds_kind` (the card's vocabulary).

**The fill (D2), once, from what the base holds**, per person in Kyiv dates:

- each change line «оформлення: 'X' на 'Y'» of `worker_journal` becomes a row
  (Y, the line's day — or the day the line names, «… з 01.11.2026»); a second
  change on one day replaces the first, and rows already dated later take Y
  too — the card's act 1 (P-154 B2);
- before them one opening row with the first line's X, unless X is
  «не вказано» (a first filling is not a change); it is dated by the
  registration line when that line names the same kind, else 1970-01-01
  (`SINCE_BEFORE_RECORDS`, never shown — the rule's «earliest row» already
  answers the earlier days);
- a person with a kind and no change line gets one row: the kind,
  `employment_kind_since`, or 1970-01-01 when the office never dated it;
- the date-only correction «оформлення 'Y': діє з 01.11.2026 (було з …)»,
  in either direction, is the card's act 2: the row (date, Y); a later date
  hands the run's rows before it back to the previous kind, an earlier one
  takes the previous run's repeats after it to Y;
- «оформлення: скасовано зміну на 'Y' з … — знову 'X' …» is act 3: every row
  of the current run takes the previous run's kind.

The table is the office's current statement and the journal is the trail
(P-154 B1): rows are only upserted or re-filed, never deleted, never
re-dated, so the lines rebuild the card's rows (`_apply_line`;
`tests/test_employment_history.py` replays generated sequences), and a
downgrade and an upgrade lose nothing.

**Repair, then constrain (invariant 10).** A line whose label is outside the
vocabulary is skipped and counted; a person whose newest row differs from the
card gets a closing row — the card's kind from `employment_kind_since` or
today — and is counted: the card wins. A line whose worker is gone is skipped
(and counted). The CHECK is created after the fill. On the plant's base of
16.11.2026 both repair counts are 0.

The downgrade drops the table and counts the rows it took; the journal lines
they were read from stay, so an upgrade fills it again.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1c7a3e9b258"
down_revision: str | None = "a4d8f2c6e913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "worker_employment_kinds"
UQ_FROM = "uq_worker_employment_kinds_from"
CK_KIND = "ck_worker_employment_kinds_kind"
KINDS_SQL = "kind IS NULL OR kind IN ('official', 'unofficial', 'trainee')"

# The earliest row's date when nothing in the base dates it. Never shown.
SINCE_BEFORE_RECORDS = date(1970, 1, 1)

# The card's words, as `core.schemas.EMPLOYMENT_KIND_LABELS` writes them into
# the journal, and «не вказано» for none. Frozen here: a migration never reads
# application code that may be reworded later.
CHANGE_LABELS: dict[str, str | None] = {
    "Офіційно": "official",
    "Неофіційно": "unofficial",
    "Стажер": "trainee",
    "не вказано": None,
}
# The registration line writes the label in lower case.
REGISTRATION_LABELS = {"офіційно": "official", "неофіційно": "unofficial", "стажер": "trainee"}

CHANGE = re.compile(r"оформлення: '([^']*)' на '([^']*)'(?: з (\d\d\.\d\d\.\d{4}))?")
CORRECTION = re.compile(r"оформлення '([^']*)': діє з (\d\d\.\d\d\.\d{4})")
BEFORE = re.compile(r"\(було з (\d\d\.\d\d\.\d{4})\)")
# «Скасувати останню зміну» (P-154 B2, act 3). Lines written before 18.12.2026
# carry the em dash, later ones a plain hyphen; a re-run reads both.
CANCEL = re.compile(
    r"оформлення: скасовано зміну на '([^']*)' з \d\d\.\d\d\.\d{4} [—-] знову '([^']*)'"
)
REGISTRATION = re.compile(r", оформлення: ([^,']+)$")

LINES_SQL = (
    "SELECT j.worker_id, j.action_type, j.details, j.actor_name, j.created_at, "
    "(j.created_at AT TIME ZONE 'Europe/Kyiv')::date AS day "
    "FROM worker_journal j JOIN workers w ON w.id = j.worker_id "
    "WHERE j.details LIKE '%оформлення%' ORDER BY j.worker_id, j.created_at, j.id"
)
GONE_SQL = (
    "SELECT count(*) FROM worker_journal j "
    "WHERE j.details LIKE '%оформлення%' "
    "AND (j.worker_id IS NULL OR NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = j.worker_id))"
)
CARDS_SQL = "SELECT id, employment_kind, employment_kind_since FROM workers"
TODAY_SQL = "SELECT (now() AT TIME ZONE 'Europe/Kyiv')::date"
INSERT_SQL = (
    f"INSERT INTO {TABLE} (worker_id, kind, valid_from, set_at, set_by_name) "
    "VALUES (:worker_id, :kind, :valid_from, coalesce(:set_at, now()), :set_by_name)"
)


def _day(text: str) -> date:
    day, month, year = (int(part) for part in text.split("."))
    return date(year, month, day)


class _Person:
    """One person's rows as the fill builds them: valid_from -> (kind, set_at, by)."""

    def __init__(self) -> None:
        self.rows: dict[date, tuple[str | None, datetime | None, str | None]] = {}
        self.registered: tuple[date, str] | None = None
        self.changed = False

    def refile(
        self, kind: str | None, stamp: tuple, first: date, until: date | None = None
    ) -> None:
        """The card's second move: rows dated `first` ≤ day < `until` take `kind`."""
        for known in list(self.rows):
            if known >= first and (until is None or known < until):
                self.rows[known] = (kind, *stamp)

    def runs(self) -> tuple[date | None, tuple[date, str | None] | None]:
        """The current run's first row and the previous run (its first row's date, kind)."""
        ordered = sorted(self.rows.items())
        if not ordered:
            return None, None
        start = len(ordered) - 1
        while start > 0 and ordered[start - 1][1][0] == ordered[-1][1][0]:
            start -= 1
        if start == 0:
            return ordered[0][0], None
        before = ordered[start - 1][1][0]
        first = start - 1
        while first > 0 and ordered[first - 1][1][0] == before:
            first -= 1
        return ordered[start][0], (ordered[first][0], before)


def _apply_line(person: _Person, action_type: str, details: str, day: date, stamp: tuple) -> bool:
    """One journal line replayed onto a person's rows by the card's rules (P-154 B2).

    False when the line names a label outside the vocabulary (skipped, counted).
    Lines that are none of the four are left alone.
    """
    if action_type == "registration":
        found = REGISTRATION.search(details)
        if found is None:
            return True
        kind = REGISTRATION_LABELS.get(found.group(1).strip())
        if kind is None:
            return False
        if person.registered is None:
            person.registered = (day, kind)
        return True
    cancel = CANCEL.search(details)
    if cancel is not None:
        if cancel.group(1) not in CHANGE_LABELS or cancel.group(2) not in CHANGE_LABELS:
            return False
        # Act 3: every row of the current run takes the previous kind.
        person.changed = True
        first, previous = person.runs()
        if first is not None and previous is not None:
            person.refile(previous[1], stamp, first)
        return True
    change = CHANGE.search(details)
    if change is not None:
        before, after = change.group(1), change.group(2)
        if before not in CHANGE_LABELS or after not in CHANGE_LABELS:
            return False
        when = _day(change.group(3)) if change.group(3) else day
        if not person.changed:
            person.changed = True
            opening = CHANGE_LABELS[before]
            if opening is not None and not person.rows:
                registered = person.registered
                since = (
                    registered[0]
                    if registered is not None and registered[1] == opening and registered[0] <= when
                    else SINCE_BEFORE_RECORDS
                )
                person.rows[since] = (opening, None, None)
        # Act 1: a second change on one day replaces the first, and every row
        # dated after the change takes its kind.
        person.rows[when] = (CHANGE_LABELS[after], *stamp)
        person.refile(CHANGE_LABELS[after], stamp, when)
        return True
    correction = CORRECTION.search(details)
    if correction is not None:
        label = correction.group(1)
        if label not in CHANGE_LABELS:
            return False
        kind = CHANGE_LABELS[label]
        moved = _day(correction.group(2))
        if not person.changed and not person.rows:
            # The row the card held before its first dated act: the
            # registration's, else the one this fill writes for a card with no
            # change line («було з …», or before the records).
            was = BEFORE.search(details)
            if person.registered is not None and person.registered[1] == kind:
                person.rows[person.registered[0]] = (kind, None, None)
            else:
                person.rows[_day(was.group(1)) if was else SINCE_BEFORE_RECORDS] = (
                    kind,
                    None,
                    None,
                )
        person.changed = True
        # Act 2: a later «Діє з» hands the run's rows before it back to the
        # previous kind; an earlier one takes the repeats after it.
        first, previous = person.runs()
        if previous is not None and first is not None and first < moved:
            person.refile(previous[1], stamp, first, moved)
        person.rows[moved] = (kind, *stamp)
        person.refile(kind, stamp, moved)
        return True
    return True


def _fill(bind) -> tuple[int, int, int, int, int]:
    """The rows of D2, inserted. Returns (rows, people, unknown, closing, gone)."""
    people: dict[int, _Person] = {}
    unknown = 0
    for line in bind.execute(sa.text(LINES_SQL)).mappings():
        person = people.setdefault(line["worker_id"], _Person())
        stamp = (line["created_at"], line["actor_name"])
        if not _apply_line(person, line["action_type"], line["details"], line["day"], stamp):
            unknown += 1

    today = bind.execute(sa.text(TODAY_SQL)).scalar_one()
    closing = 0
    inserts: list[dict] = []
    for worker_id, kind, since in bind.execute(sa.text(CARDS_SQL)).all():
        person = people.get(worker_id) or _Person()
        rows = person.rows
        if not rows:
            if kind is not None:
                rows[since or SINCE_BEFORE_RECORDS] = (kind, None, None)
        else:
            newest = max(rows)
            if rows[newest][0] != kind:
                # The card wins: the newest row always equals what every screen reads.
                valid_from = max(since or today, newest)
                rows[valid_from] = (kind, None, None)
                closing += 1
        inserts.extend(
            {
                "worker_id": worker_id,
                "kind": row_kind,
                "valid_from": valid_from,
                "set_at": set_at,
                "set_by_name": by,
            }
            for valid_from, (row_kind, set_at, by) in sorted(rows.items())
        )
    if inserts:
        bind.execute(sa.text(INSERT_SQL), inserts)
    gone = int(bind.execute(sa.text(GONE_SQL)).scalar_one())
    filled_people = len({row["worker_id"] for row in inserts})
    return len(inserts), filled_people, unknown, closing, gone


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_worker_employment_kinds_worker_id", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "set_by_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_worker_employment_kinds_set_by_id", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("set_by_name", sa.String(120), nullable=True),
        sa.UniqueConstraint("worker_id", "valid_from", name=UQ_FROM),
    )
    op.create_index("ix_worker_employment_kinds_worker_id", TABLE, ["worker_id"])
    rows, people, unknown, closing, gone = _fill(op.get_bind())
    # Repair, then constrain: the fill skipped every label outside the vocabulary.
    op.create_check_constraint(CK_KIND, TABLE, KINDS_SQL)
    print(
        f"[МІГРАЦІЯ] Оформлення за датами: рядків заповнено {rows} (людей {people}); "
        f"рядків журналу з невідомим оформленням пропущено {unknown}; "
        f"закривальних рядків за карткою додано {closing}; "
        f"рядків журналу без працівника пропущено {gone}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    dropped = int(bind.execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar_one())
    op.drop_table(TABLE)
    print(f"[МІГРАЦІЯ] Оформлення за датами прибрано: рядків видалено {dropped}")
