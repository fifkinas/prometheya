"""«Я-19»: a table drawn on the hall's scheme is a table; when it was first switched on.

Revision ID: d4a9e2c7b158
Revises: c8e3f1a7d529
Create Date: 2026-11-26

Plan P-161 D1 and D10 (26.11.2026). Until now a table on the hall's scheme was
either a `workplaces` row (`{workplace_id}`) or a table still on paper
(`{planned_code, label_uk, station_kind}`) that got its row only when somebody
pressed «Створити стіл» or «Створити всі заготовки». The plant read 21.11.2026:
100 tables on the scheme, 57 rows and 43 stubs. From this revision the paper
stub does not exist: the server creates the row the moment a table is drawn.

Repair, then constrain, in this one migration (invariant 10):

1. Every stub in the `hall` document becomes a row by the logic of
   `canvas_service.mint_paper_tables` as it stood on 26.11.2026, frozen here:
   the code trimmed and lower-cased; the name the stub's, whitespace folded,
   else the code; a stage outside the five is dropped; `INSERT … ON CONFLICT
   (code) DO NOTHING` switched off, so a code that already has a row (the
   `a1_1` case of 21.11) is linked and that row left as it is; the item
   rewritten to `{workplace_id}`; every board document (`personnel` and each
   `personnel_*`) re-keyed the way `_rekey_plans` did -- a card naming the
   stub's code takes the row's id unless that document already names the row
   -- and every rewritten document's version bumped, so a screen open on it
   reloads rather than saving the stub back.
   A stub this rule cannot make a row of -- a code that is not a code, one code
   on two stubs, a code whose row already stands elsewhere on the scheme --
   STOPS the migration with the list. It never deletes a drawn table: the
   rehearsal on the plant's dump shows whether any exists, and a person
   repairs the scheme first.
2. `workplaces.first_on_at`: the earliest trace of work for every row that is
   on or has any history -- a scan, a refusal, a quality alert, a seat, a
   label run, a tablet -- and the moment of the migration for a row that is on
   without a trace. NULL for a row that never worked (the stubs just minted,
   the benches the seed made switched off): those are still drafts of
   themselves.
3. The constraints: `ck_workplaces_first_on` (an active table knows when it was
   first switched on) and `ck_canvas_documents_hall_no_paper` (no item of the
   hall document carries `planned_code`, a jsonpath test). The column's server
   default becomes `now()` after the back-fill, so a row written by hand is
   presumed to have worked.

Down: the two constraints and the column go (the rows that lose a date are
counted). The minted rows stay rows and the scheme keeps naming them by id --
that is a valid scheme under the older rules too; there is no honest way back
to paper for a table people may have been planned at since.

Every value is spelled out rather than imported from `core.*` or `services.*`:
a migration reproduces 26 November 2026 forever. Every SQL string is a constant
(M2-20l); values travel as bound parameters.
"""

import json
import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a9e2c7b158"
down_revision: str | None = "c8e3f1a7d529"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HALL = "hall"
ACTOR = "Міграція «Я-19»"
CODE_RE = re.compile(r"[0-9a-z_]{1,16}")
STATION_KINDS = ("assembly", "welding", "soldering", "testing", "packing")
LABEL_MAX = 80

ADD_COLUMN = "ALTER TABLE workplaces ADD COLUMN IF NOT EXISTS first_on_at TIMESTAMPTZ NULL"
DROP_FIRST_ON = "ALTER TABLE workplaces DROP CONSTRAINT IF EXISTS ck_workplaces_first_on"
DROP_NO_PAPER = (
    "ALTER TABLE canvas_documents DROP CONSTRAINT IF EXISTS ck_canvas_documents_hall_no_paper"
)
ADD_FIRST_ON = (
    "ALTER TABLE workplaces ADD CONSTRAINT ck_workplaces_first_on "
    "CHECK (is_active = false OR first_on_at IS NOT NULL)"
)
ADD_NO_PAPER = (
    "ALTER TABLE canvas_documents ADD CONSTRAINT ck_canvas_documents_hall_no_paper "
    "CHECK (doc_key <> 'hall' OR NOT (items @? '$[*].payload.planned_code'))"
)
SET_DEFAULT = "ALTER TABLE workplaces ALTER COLUMN first_on_at SET DEFAULT now()"
DROP_COLUMN = "ALTER TABLE workplaces DROP COLUMN IF EXISTS first_on_at"
COUNT_DATED = "SELECT count(*) FROM workplaces WHERE first_on_at IS NOT NULL"

READ_HALL = "SELECT items, version FROM canvas_documents WHERE doc_key = :key FOR UPDATE"
WRITE_DOC = (
    "UPDATE canvas_documents SET items = CAST(:items AS jsonb), version = version + 1, "
    "updated_by_name = :actor, updated_at = now() WHERE doc_key = :key"
)
READ_BOARDS = (
    "SELECT doc_key, items FROM canvas_documents "
    "WHERE doc_key = 'personnel' OR doc_key LIKE 'personnel\\_%' ORDER BY doc_key FOR UPDATE"
)
ROWS_BY_CODE = "SELECT id, code FROM workplaces WHERE code = ANY(:codes)"
MINT = (
    "INSERT INTO workplaces (code, station_kind, label_uk, is_active, first_on_at) "
    "VALUES (:code, :kind, :label, false, NULL) "
    "ON CONFLICT (code) DO NOTHING RETURNING id"
)

# The earliest trace of work at a table; LEAST skips the NULLs of the tables
# with no trace of one kind.
TRACES = """
    (SELECT min(scanned_at) FROM stage_events e WHERE e.workplace_id = w.id),
    (SELECT min(at) FROM scan_refusals r WHERE r.workplace_id = w.id),
    (SELECT min(at) FROM quality_alerts q WHERE q.workplace_id = w.id),
    (SELECT min(bound_at) FROM workplace_bindings b WHERE b.workplace_id = w.id),
    (SELECT min(created_at) FROM label_runs l WHERE l.workplace_id = w.id),
    (SELECT min(first_seen_at) FROM station_tablets t WHERE t.workplace_id = w.id)
"""
BACKFILL = (
    "UPDATE workplaces w SET first_on_at = COALESCE(LEAST(" + TRACES + "), now()) "
    "WHERE w.first_on_at IS NULL AND (w.is_active OR LEAST(" + TRACES + ") IS NOT NULL)"
)
COUNT_ACTIVE_UNDATED = "SELECT count(*) FROM workplaces WHERE is_active AND first_on_at IS NULL"


def _say(line: str) -> None:
    print(f"[МІГРАЦІЯ] {line}")


def _items(raw: Any) -> list[Any]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    return list(raw) if isinstance(raw, list) else []


def _payload(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {}
    payload = item.get("payload")
    return payload if isinstance(payload, dict) else {}


def _is_stub(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and item.get("kind") == "workplace"
        and "planned_code" in _payload(item)
    )


def _clean_code(raw: Any) -> str | None:
    code = raw.strip().lower() if isinstance(raw, str) else ""
    return code if CODE_RE.fullmatch(code) else None


def _clean_label(raw: Any, code: str) -> str:
    label = " ".join(raw.split()) if isinstance(raw, str) else ""
    return (label or code)[:LABEL_MAX]


def _mint_stubs(conn: sa.Connection) -> None:
    hall = conn.execute(sa.text(READ_HALL), {"key": HALL}).first()
    items = _items(hall[0]) if hall is not None else []
    stubs = [item for item in items if _is_stub(item)]
    if not stubs:
        _say("Схема залу: заготовок немає — столи не створювалися")
        return

    placed = {
        _payload(item).get("workplace_id")
        for item in items
        if isinstance(item, dict) and item.get("kind") == "workplace" and not _is_stub(item)
    }
    problems: list[str] = []
    wanted: dict[str, dict[str, Any]] = {}
    for item in stubs:
        payload = _payload(item)
        raw = payload.get("planned_code")
        code = _clean_code(raw)
        if code is None:
            problems.append(f"код «{raw}» (елемент {item.get('id')}) — не код стола")
            continue
        if code in wanted:
            problems.append(f"код «{code}» стоїть на схемі двічі")
            continue
        kind = payload.get("station_kind")
        wanted[code] = {
            "code": code,
            "kind": kind if kind in STATION_KINDS else None,
            "label": _clean_label(payload.get("label_uk"), code),
            "item": item,
        }
    existing = {
        code: row_id
        for row_id, code in conn.execute(sa.text(ROWS_BY_CODE), {"codes": list(wanted)}).all()
    }
    for code, row_id in existing.items():
        if row_id in placed:
            problems.append(f"код «{code}» уже має стіл, і він стоїть на схемі окремо")
    if problems:
        _say("Схему залу не перетворено: " + "; ".join(problems))
        raise RuntimeError(
            "«Я-19»: заготовки схеми залу, з яких не зробити столів — виправте схему й "
            "запустіть міграцію знову: " + "; ".join(problems)
        )

    dropped_kinds = sum(
        1
        for entry in wanted.values()
        if entry["kind"] is None and _payload(entry["item"]).get("station_kind")
    )
    created = 0
    for entry in wanted.values():
        if entry["code"] in existing:
            continue
        row = conn.execute(
            sa.text(MINT),
            {"code": entry["code"], "kind": entry["kind"], "label": entry["label"]},
        ).first()
        if row is not None:
            created += 1
    ids = {
        code: row_id
        for row_id, code in conn.execute(sa.text(ROWS_BY_CODE), {"codes": list(wanted)}).all()
    }
    became: dict[str, int] = {}
    rewritten: list[Any] = []
    for item in items:
        if _is_stub(item):
            raw = _payload(item).get("planned_code")
            # Every stub's code was checked above; a bad one stopped the migration.
            code = _clean_code(raw) or ""
            # A board card names the stub as the stub spelled it.
            became[code] = became[raw] = ids[code]
            item = {**item, "payload": {"workplace_id": ids[code]}}
        rewritten.append(item)
    conn.execute(
        sa.text(WRITE_DOC),
        {"items": json.dumps(rewritten, ensure_ascii=False), "actor": ACTOR, "key": HALL},
    )
    _say(
        f"Схема залу: заготовок {len(stubs)} — створено вимкнених столів {created}, "
        f"прив'язано наявних {len(wanted) - created}"
        + (f", етап не з п'яти скинуто: {dropped_kinds}" if dropped_kinds else "")
    )
    _rekey_boards(conn, became)


def _rekey_boards(conn: sa.Connection, became: dict[str, int]) -> None:
    documents = conn.execute(sa.text(READ_BOARDS)).all()
    rewritten_docs = 0
    cards = 0
    for key, raw in documents:
        items = [entry for entry in _items(raw) if isinstance(entry, dict)]
        named = {
            _payload(entry).get("workplace_id")
            for entry in items
            if entry.get("kind") == "workplace"
        }
        changed = False
        kept: list[dict[str, Any]] = []
        for entry in items:
            payload = _payload(entry)
            code = payload.get("planned_code")
            workplace_id = became.get(code) if isinstance(code, str) else None
            if entry.get("kind") == "workplace" and workplace_id and workplace_id not in named:
                rest = {k: v for k, v in payload.items() if k != "planned_code"}
                entry = {**entry, "payload": {"workplace_id": workplace_id, **rest}}
                named.add(workplace_id)
                changed = True
                cards += 1
            kept.append(entry)
        if not changed:
            continue
        conn.execute(
            sa.text(WRITE_DOC),
            {"items": json.dumps(kept, ensure_ascii=False), "actor": ACTOR, "key": key},
        )
        rewritten_docs += 1
    _say(f"Плани розподілу: карток переведено на столи {cards}, планів переписано {rewritten_docs}")


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(ADD_COLUMN)
    op.execute(DROP_FIRST_ON)
    op.execute(DROP_NO_PAPER)

    _mint_stubs(conn)

    dated = conn.execute(sa.text(BACKFILL)).rowcount
    _say(f"workplaces.first_on_at: дату першого ввімкнення записано столам — {dated}")
    undated = conn.execute(sa.text(COUNT_ACTIVE_UNDATED)).scalar_one()
    if undated:
        raise RuntimeError(f"«Я-19»: увімкнених столів без дати лишилося {undated}")

    op.execute(SET_DEFAULT)
    op.execute(ADD_FIRST_ON)
    op.execute(ADD_NO_PAPER)


def downgrade() -> None:
    conn = op.get_bind()
    dated = conn.execute(sa.text(COUNT_DATED)).scalar_one()
    op.execute(DROP_NO_PAPER)
    op.execute(DROP_FIRST_ON)
    op.execute(DROP_COLUMN)
    _say(
        f"workplaces.first_on_at прибрано: столів, що втратили дату першого ввімкнення — {dated}; "
        "столи, створені із заготовок, лишаються столами"
    )
