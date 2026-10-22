"""The per-person pay sheet's trail: which person a payroll run was for

Revision ID: b3e8d1f4a627
Revises: f4b7d2e9a516
Create Date: 2026-10-22

Batch «Ж», item «Ж-6» (designed 22.10.2026, decision 6). The payroll workbook
writes one `salary_report_runs` row per run; the per-person pay sheet
(`GET /director/export/salary/worker/{id}`) writes one too, because one
person's pay is the most sensitive read in the system, and the question
«хто дивився мою зарплату» must have an answer. One column says which person:

  * **`salary_report_runs.worker_id`** INTEGER NULL,
    `fk_salary_report_runs_worker_id` → `workers.id` ON DELETE SET NULL (the
    run happened, and keeps having happened after the card is gone -- the
    pattern of `generated_by_id` beside it). NULL on every plant workbook run,
    which is what the run list in «Оплати» filters by.
  * **`ix_salary_report_runs_worker_id`** -- one person's runs, newest first.

**Repair, then constrain (invariant 10).** Nothing to repair: the column is new
and NULL on every existing row, and SET NULL never refuses a delete.

**The downgrade is lossy and says so in the log.** One release back a run has
no person: the person sheets' rows stay (their `pricing_note` names the person,
so each run still says whose it was), the column and the index go, and the
log counts how many runs lost their person.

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
COLUMN = "worker_id"
FK = "fk_salary_report_runs_worker_id"
INDEX = "ix_salary_report_runs_worker_id"

COUNT_PERSON_RUNS = f"SELECT count(*) FROM {RUNS} WHERE {COLUMN} IS NOT NULL"


def upgrade() -> None:
    op.add_column(RUNS, sa.Column(COLUMN, sa.Integer(), nullable=True))
    op.create_foreign_key(FK, RUNS, WORKERS, [COLUMN], ["id"], ondelete="SET NULL")
    op.create_index(INDEX, RUNS, [COLUMN])
    print("[МІГРАЦІЯ] Відомості за період: у журналі розрахунків з'явилась особа (порожня)")


def downgrade() -> None:
    conn = op.get_bind()
    person_runs = conn.execute(sa.text(COUNT_PERSON_RUNS)).scalar_one()
    print(f"[МІГРАЦІЯ] Розрахунків, що втратять особу: {person_runs}; самі рядки залишаються")
    op.drop_index(INDEX, table_name=RUNS)
    op.drop_constraint(FK, RUNS, type_="foreignkey")
    op.drop_column(RUNS, COLUMN)
