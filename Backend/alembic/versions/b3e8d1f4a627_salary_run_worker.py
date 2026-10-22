"""The per-person pay sheet's trail: what kind of payroll run, and for which person

Revision ID: b3e8d1f4a627
Revises: f4b7d2e9a516
Create Date: 2026-10-22

Batch «Ж», item «Ж-6» (designed 22.10.2026, decision 6). The payroll workbook
writes one `salary_report_runs` row per run; the per-person pay sheet
(`GET /director/export/salary/worker/{id}`) writes one too, because one
person's pay is the most sensitive read in the system, and the question
«хто дивився мою зарплату» must have an answer. Two columns:

  * **`salary_report_runs.kind`** VARCHAR(16) NOT NULL DEFAULT 'workbook',
    `ck_salary_report_runs_kind` IN ('workbook', 'person'). What the run list
    in «Оплати» filters by. Amended in place on 23.10.2026 while unshipped
    (the «Р-23» precedent, `docs/database.md`) after the review: the first
    version read «no person» as «the plant's workbook», and a SET NULL key
    turns every sheet of a deleted person into exactly that.
  * **`salary_report_runs.worker_id`** INTEGER NULL,
    `fk_salary_report_runs_worker_id` → `workers.id` ON DELETE SET NULL (the
    run happened, and keeps having happened after the card is gone -- the
    pattern of `generated_by_id` beside it). Says whose sheet it was while
    the card exists; `kind` says it was a person's sheet for ever.
  * **`ix_salary_report_runs_worker_id`** -- one person's runs, newest first.

**Repair, then constrain (invariant 10).** `kind` arrives as 'workbook' on
every existing row, then a row whose `pricing_note` is a person sheet's own
sentence («Відомість за період для …») is marked 'person' before the CHECK
goes on. On the plant that is none; on a database that went down and up
again it is every person sheet, so the round trip keeps the kind. The log
counts them.

**The downgrade is lossy and says so in the log.** One release back a run has
no kind and no person: the person sheets' rows stay (their `pricing_note`
names the person, so each run still says whose it was, and the upgrade
reads the kind back from it), the columns, the CHECK and the index go, and
the log counts how many person sheets lose them.

Every SQL string interpolates constants only (M2-20l).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3e8d1f4a627"
down_revision: str | None = "f4b7d2e9a516"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNS = "salary_report_runs"
WORKERS = "workers"
KIND = "kind"
KIND_CHECK = "ck_salary_report_runs_kind"
KIND_RULE = "kind IN ('workbook', 'person')"
COLUMN = "worker_id"
FK = "fk_salary_report_runs_worker_id"
INDEX = "ix_salary_report_runs_worker_id"

# The sentence `services/pay_sheet.record` writes into `pricing_note`; a
# workbook's note starts «Ставки: …» or is NULL (before «Щ»).
PERSON_NOTE = "Відомість за період для "
MARK_PERSON_RUNS = (
    f"UPDATE {RUNS} SET {KIND} = 'person' WHERE starts_with(pricing_note, '{PERSON_NOTE}')"
)
COUNT_PERSON_RUNS = f"SELECT count(*) FROM {RUNS} WHERE {KIND} = 'person'"


def upgrade() -> None:
    conn = op.get_bind()
    op.add_column(
        RUNS, sa.Column(KIND, sa.String(length=16), nullable=False, server_default="workbook")
    )
    marked = conn.execute(sa.text(MARK_PERSON_RUNS)).rowcount
    op.create_check_constraint(KIND_CHECK, RUNS, KIND_RULE)
    op.add_column(RUNS, sa.Column(COLUMN, sa.Integer(), nullable=True))
    op.create_foreign_key(FK, RUNS, WORKERS, [COLUMN], ["id"], ondelete="SET NULL")
    op.create_index(INDEX, RUNS, [COLUMN])
    print(
        "[МІГРАЦІЯ] Відомості за період: у журналі розрахунків з'явились вид і особа; "
        f"відомостей однієї особи, упізнаних за приміткою: {marked}"
    )


def downgrade() -> None:
    conn = op.get_bind()
    person_runs = conn.execute(sa.text(COUNT_PERSON_RUNS)).scalar_one()
    print(
        f"[МІГРАЦІЯ] Відомостей однієї особи, що втратять вид і особу: {person_runs}; "
        "самі рядки залишаються"
    )
    op.drop_index(INDEX, table_name=RUNS)
    op.drop_constraint(FK, RUNS, type_="foreignkey")
    op.drop_column(RUNS, COLUMN)
    op.drop_constraint(KIND_CHECK, RUNS, type_="check")
    op.drop_column(RUNS, KIND)
