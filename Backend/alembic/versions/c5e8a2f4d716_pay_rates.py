"""Salary rates become a list: `pay_rates` with dated amounts, a rate per post,
a personal rate per person, and the frozen rate on every receipt line

Revision ID: c5e8a2f4d716
Revises: f3a8c6d2e914
Create Date: 2026-10-16

Batch «Щ», the owner on 16.10.2026:
«Ставки зарплати почему сейчас на сайте нельзя добавлять или удалять».
Until now the plant had exactly two prices for an hour, `payroll_settings.rate_high` / `rate_low`, and a per-post flag
`specializations.is_high_rate` choosing between them. This migration turns the
pair into rows:

  * **`pay_rates`** -- the dictionary: a name (`uq_pay_rates_label` on
    `lower(label_uk)` over every row, retired ones included), who created it,
    and `retired_at` (a rate is retired, never deleted -- days were priced by
    it).
  * **`pay_rate_amounts`** -- a rate's amount from a date (`valid_from`,
    `uq_pay_rate_amounts_from`, `ck_pay_rate_amounts_amount` > 0). The amount
    on a day is the row with the greatest `valid_from` not after it, or the
    earliest row when the day precedes them all.
  * **`worker_pay_rates`** -- one person's own amount from a date; a NULL
    amount is the entry «за посадою» that ends it (`ck_worker_pay_rates_amount`,
    `uq_worker_pay_rates_from`).
  * `specializations.pay_rate_id` (NOT NULL, RESTRICT) replaces `is_high_rate`;
    `payroll_settings.default_pay_rate_id` (NOT NULL, RESTRICT) prices a day with
    no known post and is what a new post is born on; the singleton's
    `rate_high` / `rate_low` and their two CHECKs go.
  * `paid_days.rate_amount` / `rate_label` -- what a line was priced with (NULL
    on every line paid before this); `payouts.rate_high` / `rate_low` become
    nullable and `ck_payouts_rates` admits the NULL pair a new receipt writes;
    `salary_report_runs.rate_high` / `rate_low` nullable, `pricing_note` added.

**The seed.** «Висока» takes the singleton's `rate_high`, «Звичайна» its
`rate_low`, both from `SEED_FROM` (the date this migration was written -- a
rate prices every earlier day by its earliest amount anyway). A post flagged
`is_high_rate` points at «Висока», every other post at «Звичайна»; the default
is «Звичайна» (a day with no known post priced LOW, as before). No receipt and
no workbook row is touched: the old ones keep their pair.

**Repair, then constrain (invariant 10).** A database with no singleton row
gets one, seeded at the shipped 180/150 and named in the log. A `pay_rates`,
`pay_rate_amounts` or `worker_pay_rates` somebody started by hand is adopted:
every missing column is added, a rate whose name already exists (any case) is
reused rather than inserted twice, an amount row with no amount or a non-
positive one is removed and named before the CHECK.

**The downgrade is lossy and says so.** The singleton's pair comes back from
the amounts in force today of the rows named «Висока» and «Звичайна» (the
default rate's, then 180/150, when one is gone), rounded to whole hryvnia --
the old column is an integer. `is_high_rate` is «the post's rate is the one
named «Висока»»: a post on any third rate comes back LOW. A receipt written
after this migration (NULL pair) gets the highest and lowest amount its lines
were priced with; a workbook row, the restored pair. Every personal rate and
every rate but the pair is dropped, and the log counts them.

Every value is spelled out here rather than imported from `core.*` or
`services.*`: a migration has to reproduce 16 October 2026 forever. Every SQL
string interpolates constants only (M2-20l). The work is done by `apply(conn)`
and `revert(conn)` over a plain connection, so `tests/test_sh_schema.py` runs
the same code the deploy runs, inside its own rolled-back transaction.
"""

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e8a2f4d716"
down_revision: str | None = "f3a8c6d2e914"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RATES = "pay_rates"
AMOUNTS = "pay_rate_amounts"
PERSONAL = "worker_pay_rates"

HIGH_LABEL = "Висока"
LOW_LABEL = "Звичайна"
SEED_FROM = "2026-10-16"
# The shipped pair, for a database whose singleton row is missing.
FALLBACK_HIGH = 180
FALLBACK_LOW = 150

TABLE_EXISTS = "SELECT to_regclass(:t) IS NOT NULL"
COLUMN_EXISTS = (
    "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c)"
)

# ------------------------------------------------------------------------------
# upgrade
# ------------------------------------------------------------------------------

CREATE_RATES = f"""
CREATE TABLE IF NOT EXISTS {RATES} (
    id SERIAL PRIMARY KEY
)
"""
RATES_COLUMNS = (
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS label_uk VARCHAR(60)",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS created_by_id INTEGER",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS created_by_name VARCHAR(120)",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS retired_at TIMESTAMPTZ",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS retired_by_id INTEGER",
    f"ALTER TABLE {RATES} ADD COLUMN IF NOT EXISTS retired_by_name VARCHAR(120)",
)
CREATE_AMOUNTS = f"""
CREATE TABLE IF NOT EXISTS {AMOUNTS} (
    id SERIAL PRIMARY KEY
)
"""
AMOUNTS_COLUMNS = (
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS rate_id INTEGER",
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS amount NUMERIC(10, 2)",
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS valid_from DATE",
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS set_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS set_by_id INTEGER",
    f"ALTER TABLE {AMOUNTS} ADD COLUMN IF NOT EXISTS set_by_name VARCHAR(120)",
)
CREATE_PERSONAL = f"""
CREATE TABLE IF NOT EXISTS {PERSONAL} (
    id SERIAL PRIMARY KEY
)
"""
PERSONAL_COLUMNS = (
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS worker_id INTEGER",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS amount NUMERIC(10, 2)",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS valid_from DATE",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS note VARCHAR(200)",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS set_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS set_by_id INTEGER",
    f"ALTER TABLE {PERSONAL} ADD COLUMN IF NOT EXISTS set_by_name VARCHAR(120)",
)

# What a hand-made table may hold that the constraints below refuse.
RATES_WITHOUT_NAME = (
    f"UPDATE {RATES} SET label_uk = 'Ставка ' || id WHERE label_uk IS NULL OR btrim(label_uk) = ''"
)
RATES_NAME_TWINS = f"""
DELETE FROM {RATES} r USING {RATES} keep
WHERE lower(r.label_uk) = lower(keep.label_uk) AND r.id > keep.id
  AND NOT EXISTS (SELECT 1 FROM {AMOUNTS} a WHERE a.rate_id = r.id)
"""
RATES_NAME_TWINS_RENAME = f"""
UPDATE {RATES} r SET label_uk = left(r.label_uk, 50) || ' (' || r.id || ')'
FROM {RATES} keep
WHERE lower(r.label_uk) = lower(keep.label_uk) AND r.id > keep.id
"""
BAD_AMOUNTS = f"""
DELETE FROM {AMOUNTS}
WHERE amount IS NULL OR amount <= 0 OR valid_from IS NULL OR rate_id IS NULL
   OR rate_id NOT IN (SELECT id FROM {RATES})
"""
AMOUNT_TWINS = f"""
DELETE FROM {AMOUNTS} a USING {AMOUNTS} keep
WHERE a.rate_id = keep.rate_id AND a.valid_from = keep.valid_from AND a.id > keep.id
"""
BAD_PERSONAL = f"""
DELETE FROM {PERSONAL}
WHERE worker_id IS NULL OR valid_from IS NULL OR (amount IS NOT NULL AND amount <= 0)
   OR worker_id NOT IN (SELECT id FROM workers)
"""
PERSONAL_TWINS = f"""
DELETE FROM {PERSONAL} p USING {PERSONAL} keep
WHERE p.worker_id = keep.worker_id AND p.valid_from = keep.valid_from AND p.id > keep.id
"""

CONSTRAIN = (
    f"ALTER TABLE {RATES} ALTER COLUMN label_uk SET NOT NULL",
    f"ALTER TABLE {RATES} DROP CONSTRAINT IF EXISTS fk_pay_rates_created_by_id",
    f"ALTER TABLE {RATES} ADD CONSTRAINT fk_pay_rates_created_by_id "
    "FOREIGN KEY (created_by_id) REFERENCES workers (id) ON DELETE SET NULL",
    f"ALTER TABLE {RATES} DROP CONSTRAINT IF EXISTS fk_pay_rates_retired_by_id",
    f"ALTER TABLE {RATES} ADD CONSTRAINT fk_pay_rates_retired_by_id "
    "FOREIGN KEY (retired_by_id) REFERENCES workers (id) ON DELETE SET NULL",
    "DROP INDEX IF EXISTS uq_pay_rates_label",
    f"CREATE UNIQUE INDEX uq_pay_rates_label ON {RATES} (lower(label_uk))",
    f"ALTER TABLE {AMOUNTS} ALTER COLUMN rate_id SET NOT NULL",
    f"ALTER TABLE {AMOUNTS} ALTER COLUMN amount SET NOT NULL",
    f"ALTER TABLE {AMOUNTS} ALTER COLUMN valid_from SET NOT NULL",
    f"ALTER TABLE {AMOUNTS} DROP CONSTRAINT IF EXISTS fk_pay_rate_amounts_rate_id",
    f"ALTER TABLE {AMOUNTS} ADD CONSTRAINT fk_pay_rate_amounts_rate_id "
    f"FOREIGN KEY (rate_id) REFERENCES {RATES} (id) ON DELETE RESTRICT",
    f"ALTER TABLE {AMOUNTS} DROP CONSTRAINT IF EXISTS fk_pay_rate_amounts_set_by_id",
    f"ALTER TABLE {AMOUNTS} ADD CONSTRAINT fk_pay_rate_amounts_set_by_id "
    "FOREIGN KEY (set_by_id) REFERENCES workers (id) ON DELETE SET NULL",
    f"ALTER TABLE {AMOUNTS} DROP CONSTRAINT IF EXISTS ck_pay_rate_amounts_amount",
    f"ALTER TABLE {AMOUNTS} ADD CONSTRAINT ck_pay_rate_amounts_amount CHECK (amount > 0)",
    f"ALTER TABLE {AMOUNTS} DROP CONSTRAINT IF EXISTS uq_pay_rate_amounts_from",
    f"ALTER TABLE {AMOUNTS} ADD CONSTRAINT uq_pay_rate_amounts_from UNIQUE (rate_id, valid_from)",
    f"ALTER TABLE {PERSONAL} ALTER COLUMN worker_id SET NOT NULL",
    f"ALTER TABLE {PERSONAL} ALTER COLUMN valid_from SET NOT NULL",
    f"ALTER TABLE {PERSONAL} DROP CONSTRAINT IF EXISTS fk_worker_pay_rates_worker_id",
    f"ALTER TABLE {PERSONAL} ADD CONSTRAINT fk_worker_pay_rates_worker_id "
    "FOREIGN KEY (worker_id) REFERENCES workers (id) ON DELETE CASCADE",
    f"ALTER TABLE {PERSONAL} DROP CONSTRAINT IF EXISTS fk_worker_pay_rates_set_by_id",
    f"ALTER TABLE {PERSONAL} ADD CONSTRAINT fk_worker_pay_rates_set_by_id "
    "FOREIGN KEY (set_by_id) REFERENCES workers (id) ON DELETE SET NULL",
    f"ALTER TABLE {PERSONAL} DROP CONSTRAINT IF EXISTS ck_worker_pay_rates_amount",
    f"ALTER TABLE {PERSONAL} ADD CONSTRAINT ck_worker_pay_rates_amount "
    "CHECK (amount IS NULL OR amount > 0)",
    f"ALTER TABLE {PERSONAL} DROP CONSTRAINT IF EXISTS uq_worker_pay_rates_from",
    f"ALTER TABLE {PERSONAL} ADD CONSTRAINT uq_worker_pay_rates_from "
    "UNIQUE (worker_id, valid_from)",
    f"CREATE INDEX IF NOT EXISTS ix_worker_pay_rates_worker_id ON {PERSONAL} (worker_id)",
)

SINGLETON_ROW = "SELECT rate_high, rate_low FROM payroll_settings WHERE id = 1"
INSERT_SINGLETON = (
    "INSERT INTO payroll_settings (id, rate_high, rate_low) "
    f"VALUES (1, {FALLBACK_HIGH}, {FALLBACK_LOW})"
)
FIND_RATE = f"SELECT id FROM {RATES} WHERE lower(label_uk) = lower(:label) ORDER BY id LIMIT 1"
INSERT_RATE = (
    f"INSERT INTO {RATES} (label_uk, created_by_name) VALUES (:label, 'Міграція') RETURNING id"
)
SEED_AMOUNT = f"""
INSERT INTO {AMOUNTS} (rate_id, amount, valid_from, set_by_name)
VALUES (:rate, :amount, DATE '{SEED_FROM}', 'Міграція')
ON CONFLICT (rate_id, valid_from) DO NOTHING
"""

ADD_POST_LINK = "ALTER TABLE specializations ADD COLUMN IF NOT EXISTS pay_rate_id INTEGER"
FILL_POST_LINK = """
UPDATE specializations
SET pay_rate_id = CASE WHEN is_high_rate THEN :high ELSE :low END
WHERE pay_rate_id IS NULL OR pay_rate_id NOT IN (SELECT id FROM pay_rates)
"""
CONSTRAIN_POST_LINK = (
    "ALTER TABLE specializations ALTER COLUMN pay_rate_id SET NOT NULL",
    "ALTER TABLE specializations DROP CONSTRAINT IF EXISTS fk_specializations_pay_rate_id",
    "ALTER TABLE specializations ADD CONSTRAINT fk_specializations_pay_rate_id "
    f"FOREIGN KEY (pay_rate_id) REFERENCES {RATES} (id) ON DELETE RESTRICT",
    "CREATE INDEX IF NOT EXISTS ix_specializations_pay_rate_id ON specializations (pay_rate_id)",
    "ALTER TABLE specializations DROP COLUMN IF EXISTS is_high_rate",
)
COUNT_POSTS = """
SELECT count(*) FILTER (WHERE pay_rate_id = :high), count(*) FILTER (WHERE pay_rate_id = :low)
FROM specializations
"""

ADD_DEFAULT = "ALTER TABLE payroll_settings ADD COLUMN IF NOT EXISTS default_pay_rate_id INTEGER"
FILL_DEFAULT = """
UPDATE payroll_settings SET default_pay_rate_id = :low
WHERE default_pay_rate_id IS NULL OR default_pay_rate_id NOT IN (SELECT id FROM pay_rates)
"""
CONSTRAIN_DEFAULT = (
    "ALTER TABLE payroll_settings ALTER COLUMN default_pay_rate_id SET NOT NULL",
    "ALTER TABLE payroll_settings DROP CONSTRAINT IF EXISTS fk_payroll_settings_default_pay_rate_id",
    "ALTER TABLE payroll_settings ADD CONSTRAINT fk_payroll_settings_default_pay_rate_id "
    f"FOREIGN KEY (default_pay_rate_id) REFERENCES {RATES} (id) ON DELETE RESTRICT",
    "ALTER TABLE payroll_settings DROP CONSTRAINT IF EXISTS ck_payroll_settings_rate_high",
    "ALTER TABLE payroll_settings DROP CONSTRAINT IF EXISTS ck_payroll_settings_rate_low",
    "ALTER TABLE payroll_settings DROP COLUMN IF EXISTS rate_high",
    "ALTER TABLE payroll_settings DROP COLUMN IF EXISTS rate_low",
)

NEW_PAYOUT_RATES = "(rate_high IS NULL AND rate_low IS NULL) OR (rate_high IS NOT NULL AND rate_low IS NOT NULL AND rate_high > 0 AND rate_low > 0)"
OLD_PAYOUT_RATES = "rate_high > 0 AND rate_low > 0"
RECEIPTS = (
    "ALTER TABLE payouts ALTER COLUMN rate_high DROP NOT NULL",
    "ALTER TABLE payouts ALTER COLUMN rate_low DROP NOT NULL",
    "ALTER TABLE payouts DROP CONSTRAINT IF EXISTS ck_payouts_rates",
    f"ALTER TABLE payouts ADD CONSTRAINT ck_payouts_rates CHECK ({NEW_PAYOUT_RATES})",
    "ALTER TABLE paid_days ADD COLUMN IF NOT EXISTS rate_amount NUMERIC(10, 2)",
    "ALTER TABLE paid_days ADD COLUMN IF NOT EXISTS rate_label VARCHAR(60)",
    "ALTER TABLE salary_report_runs ALTER COLUMN rate_high DROP NOT NULL",
    "ALTER TABLE salary_report_runs ALTER COLUMN rate_low DROP NOT NULL",
    "ALTER TABLE salary_report_runs ADD COLUMN IF NOT EXISTS pricing_note VARCHAR",
)

# ------------------------------------------------------------------------------
# downgrade
# ------------------------------------------------------------------------------

# The amount of the rate named :label in force today (Kyiv), or the earliest.
AMOUNT_IN_FORCE = f"""
SELECT a.amount FROM {AMOUNTS} a JOIN {RATES} r ON r.id = a.rate_id
WHERE lower(r.label_uk) = lower(:label)
ORDER BY (a.valid_from <= (now() AT TIME ZONE 'Europe/Kyiv')::date) DESC,
         CASE WHEN a.valid_from <= (now() AT TIME ZONE 'Europe/Kyiv')::date
              THEN a.valid_from END DESC NULLS LAST,
         a.valid_from
LIMIT 1
"""
DEFAULT_IN_FORCE = f"""
SELECT a.amount FROM {AMOUNTS} a JOIN payroll_settings s ON s.default_pay_rate_id = a.rate_id
WHERE s.id = 1
ORDER BY (a.valid_from <= (now() AT TIME ZONE 'Europe/Kyiv')::date) DESC,
         CASE WHEN a.valid_from <= (now() AT TIME ZONE 'Europe/Kyiv')::date
              THEN a.valid_from END DESC NULLS LAST,
         a.valid_from
LIMIT 1
"""
RESTORE_SINGLETON = (
    "ALTER TABLE payroll_settings ADD COLUMN IF NOT EXISTS rate_high INTEGER "
    f"NOT NULL DEFAULT {FALLBACK_HIGH}",
    "ALTER TABLE payroll_settings ADD COLUMN IF NOT EXISTS rate_low INTEGER "
    f"NOT NULL DEFAULT {FALLBACK_LOW}",
)
SET_SINGLETON = "UPDATE payroll_settings SET rate_high = :high, rate_low = :low WHERE id = 1"
RESTORE_SINGLETON_CHECKS = (
    "ALTER TABLE payroll_settings ADD CONSTRAINT ck_payroll_settings_rate_high "
    "CHECK (rate_high > 0)",
    "ALTER TABLE payroll_settings ADD CONSTRAINT ck_payroll_settings_rate_low CHECK (rate_low > 0)",
    "ALTER TABLE payroll_settings DROP CONSTRAINT IF EXISTS fk_payroll_settings_default_pay_rate_id",
    "ALTER TABLE payroll_settings DROP COLUMN IF EXISTS default_pay_rate_id",
)
RESTORE_FLAG = (
    "ALTER TABLE specializations ADD COLUMN IF NOT EXISTS is_high_rate BOOLEAN "
    "NOT NULL DEFAULT false",
)
SET_FLAG = f"""
UPDATE specializations s SET is_high_rate = (lower(r.label_uk) = lower('{HIGH_LABEL}'))
FROM {RATES} r WHERE r.id = s.pay_rate_id
"""
THIRD_RATE_POSTS = f"""
SELECT count(*) FROM specializations s JOIN {RATES} r ON r.id = s.pay_rate_id
WHERE lower(r.label_uk) NOT IN (lower('{HIGH_LABEL}'), lower('{LOW_LABEL}'))
"""
DROP_POST_LINK = (
    "ALTER TABLE specializations DROP CONSTRAINT IF EXISTS fk_specializations_pay_rate_id",
    "DROP INDEX IF EXISTS ix_specializations_pay_rate_id",
    "ALTER TABLE specializations DROP COLUMN IF EXISTS pay_rate_id",
)
NEW_RECEIPTS = "SELECT count(*) FROM payouts WHERE rate_high IS NULL OR rate_low IS NULL"
FILL_RECEIPT_PAIR = """
UPDATE payouts p SET
    rate_high = COALESCE(lines.top, :high),
    rate_low = COALESCE(lines.bottom, :low)
FROM (
    SELECT q.id, max(d.rate_amount) AS top, min(d.rate_amount) AS bottom
    FROM payouts q LEFT JOIN paid_days d ON d.payout_id = q.id
    WHERE q.rate_high IS NULL OR q.rate_low IS NULL
    GROUP BY q.id
) lines
WHERE lines.id = p.id
"""
FILL_RUN_PAIR = """
UPDATE salary_report_runs SET rate_high = :high, rate_low = :low
WHERE rate_high IS NULL OR rate_low IS NULL
"""
RESTORE_RECEIPTS = (
    "ALTER TABLE payouts DROP CONSTRAINT IF EXISTS ck_payouts_rates",
    f"ALTER TABLE payouts ADD CONSTRAINT ck_payouts_rates CHECK ({OLD_PAYOUT_RATES})",
    "ALTER TABLE payouts ALTER COLUMN rate_high SET NOT NULL",
    "ALTER TABLE payouts ALTER COLUMN rate_low SET NOT NULL",
    "ALTER TABLE paid_days DROP COLUMN IF EXISTS rate_amount",
    "ALTER TABLE paid_days DROP COLUMN IF EXISTS rate_label",
    "ALTER TABLE salary_report_runs ALTER COLUMN rate_high SET NOT NULL",
    "ALTER TABLE salary_report_runs ALTER COLUMN rate_low SET NOT NULL",
    "ALTER TABLE salary_report_runs DROP COLUMN IF EXISTS pricing_note",
)
COUNT_PERSONAL = f"SELECT count(*) FROM {PERSONAL} WHERE amount IS NOT NULL"
COUNT_OTHER_RATES = f"""
SELECT count(*) FROM {RATES}
WHERE lower(label_uk) NOT IN (lower('{HIGH_LABEL}'), lower('{LOW_LABEL}'))
"""
DROP_TABLES = (
    f"DROP TABLE IF EXISTS {PERSONAL}",
    f"DROP TABLE IF EXISTS {AMOUNTS}",
    f"DROP TABLE IF EXISTS {RATES}",
)


def _exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(TABLE_EXISTS), {"t": f"public.{table}"}).scalar())


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute(sa.text(COLUMN_EXISTS), {"t": table, "c": column}).scalar())


def _adopt(conn, create: str, table: str, columns: tuple[str, ...]) -> None:
    """Create the table, or add to a hand-made one every column it lacks."""
    found = _exists(conn, table)
    conn.exec_driver_sql(create)
    for statement in columns:
        conn.exec_driver_sql(statement)
    if found:
        print(f"[МІГРАЦІЯ] Таблицю {table} знайдено готовою — прийнято, додано відсутні стовпці")


def _repair(conn, sql: str, what: str) -> None:
    count = conn.exec_driver_sql(sql).rowcount
    if count:
        print(f"[МІГРАЦІЯ] {what}: {count}")


def _rate(conn, label: str, amount: int) -> int:
    """The rate named `label`, created when missing, with its seed amount."""
    found = conn.execute(sa.text(FIND_RATE), {"label": label}).scalar()
    rate_id = (
        found
        if found is not None
        else conn.execute(sa.text(INSERT_RATE), {"label": label}).scalar_one()
    )
    conn.execute(sa.text(SEED_AMOUNT), {"rate": rate_id, "amount": amount})
    return int(rate_id)


def apply(conn) -> None:
    """The whole upgrade, on a plain connection (the test runs it too)."""
    _adopt(conn, CREATE_RATES, RATES, RATES_COLUMNS)
    _adopt(conn, CREATE_AMOUNTS, AMOUNTS, AMOUNTS_COLUMNS)
    _adopt(conn, CREATE_PERSONAL, PERSONAL, PERSONAL_COLUMNS)
    _repair(conn, RATES_WITHOUT_NAME, "Ставкам без назви дано назву «Ставка N»")
    _repair(conn, RATES_NAME_TWINS, "Видалено порожні ставки-двійники за назвою")
    _repair(conn, RATES_NAME_TWINS_RENAME, "Ставки-двійники за назвою перейменовано з номером")
    _repair(conn, BAD_AMOUNTS, "Видалено суми ставок без суми, дати чи ставки або не більші за 0")
    _repair(conn, AMOUNT_TWINS, "Видалено повторні суми однієї ставки з однієї дати")
    _repair(conn, BAD_PERSONAL, "Видалено особисті ставки без людини, дати або не більші за 0")
    _repair(conn, PERSONAL_TWINS, "Видалено повторні особисті ставки однієї людини з однієї дати")
    for statement in CONSTRAIN:
        conn.exec_driver_sql(statement)

    row = conn.exec_driver_sql(SINGLETON_ROW).first()
    if row is None:
        conn.exec_driver_sql(INSERT_SINGLETON)
        print(
            "[МІГРАЦІЯ] Рядка payroll_settings не було — створено з ставками "
            f"{FALLBACK_HIGH}/{FALLBACK_LOW}"
        )
        high_amount, low_amount = FALLBACK_HIGH, FALLBACK_LOW
    else:
        high_amount, low_amount = int(row[0]), int(row[1])

    high = _rate(conn, HIGH_LABEL, high_amount)
    low = _rate(conn, LOW_LABEL, low_amount)

    conn.exec_driver_sql(ADD_POST_LINK)
    if _has_column(conn, "specializations", "is_high_rate"):
        conn.execute(sa.text(FILL_POST_LINK), {"high": high, "low": low})
    else:
        conn.execute(
            sa.text(
                "UPDATE specializations SET pay_rate_id = :low WHERE pay_rate_id IS NULL "
                "OR pay_rate_id NOT IN (SELECT id FROM pay_rates)"
            ),
            {"low": low},
        )
    on_high, on_low = conn.execute(sa.text(COUNT_POSTS), {"high": high, "low": low}).one()
    for statement in CONSTRAIN_POST_LINK:
        conn.exec_driver_sql(statement)

    conn.exec_driver_sql(ADD_DEFAULT)
    conn.execute(sa.text(FILL_DEFAULT), {"low": low})
    for statement in CONSTRAIN_DEFAULT:
        conn.exec_driver_sql(statement)

    for statement in RECEIPTS:
        conn.exec_driver_sql(statement)

    print(
        f"[МІГРАЦІЯ] Ставки зарплати тепер списком: «{HIGH_LABEL}» {high_amount} ₴/год "
        f"({on_high} посад), «{LOW_LABEL}» {low_amount} ₴/год ({on_low} посад, типова) "
        f"з {SEED_FROM}; квитанції й розрахунки не змінено"
    )


def upgrade() -> None:
    apply(op.get_bind())


def _whole(amount) -> int:
    """Whole hryvnia, half up -- the old singleton column is an integer."""
    return int(Decimal(amount).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def revert(conn) -> None:
    """The whole downgrade, on a plain connection (the test runs it too)."""
    high = conn.execute(sa.text(AMOUNT_IN_FORCE), {"label": HIGH_LABEL}).scalar()
    low = conn.execute(sa.text(AMOUNT_IN_FORCE), {"label": LOW_LABEL}).scalar()
    fallback = conn.exec_driver_sql(DEFAULT_IN_FORCE).scalar()
    high_amount = _whole(high) if high is not None else FALLBACK_HIGH
    low_amount = (
        _whole(low)
        if low is not None
        else (_whole(fallback) if fallback is not None else FALLBACK_LOW)
    )

    personal = conn.exec_driver_sql(COUNT_PERSONAL).scalar()
    others = conn.exec_driver_sql(COUNT_OTHER_RATES).scalar()
    third = conn.exec_driver_sql(THIRD_RATE_POSTS).scalar()
    receipts = conn.exec_driver_sql(NEW_RECEIPTS).scalar()

    for statement in RESTORE_SINGLETON:
        conn.exec_driver_sql(statement)
    conn.execute(sa.text(SET_SINGLETON), {"high": high_amount, "low": low_amount})
    for statement in RESTORE_SINGLETON_CHECKS:
        conn.exec_driver_sql(statement)

    for statement in RESTORE_FLAG:
        conn.exec_driver_sql(statement)
    conn.exec_driver_sql(SET_FLAG)
    for statement in DROP_POST_LINK:
        conn.exec_driver_sql(statement)

    conn.execute(sa.text(FILL_RECEIPT_PAIR), {"high": high_amount, "low": low_amount})
    conn.execute(sa.text(FILL_RUN_PAIR), {"high": high_amount, "low": low_amount})
    for statement in RESTORE_RECEIPTS:
        conn.exec_driver_sql(statement)

    for statement in DROP_TABLES:
        conn.exec_driver_sql(statement)

    print(
        f"[МІГРАЦІЯ] Ставки повернуто парою {high_amount}/{low_amount} (цілі гривні); "
        f"втрачено особистих ставок: {personal}, інших ставок списку: {others}; "
        f"посад на третій ставці (тепер звичайна): {third}; "
        f"нових квитанцій, яким пару взято з їхніх рядків: {receipts}"
    )


def downgrade() -> None:
    revert(op.get_bind())
