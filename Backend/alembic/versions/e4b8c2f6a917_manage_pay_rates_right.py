"""The rates and the rules of «Оплати» get a right of their own («БХ-2a»)

Revision ID: e4b8c2f6a917
Revises: d7a2c4f9b631
Create Date: 2026-12-10

`export_salary` opened both who pays and how the plant pays, so «Бухгалтер»,
who is to pay by the rules and never write them, could also create and price
a rate, re-price one person, move «Премія від», the coefficient and
«Премія діє з», and the date «Виплати ведуться з». Those writes now ask for
`manage_pay_rates`; the reads, paying a day, voiding it, the premium receipt
and its void, the sheets and the workers' pay questions stay on
`export_salary`.

  * **Bundles.** `manage_pay_rates` is seeded to every bundle that holds
    `export_salary` today, builtin or hand-made, post bundle or not, except
    the builtin «Бухгалтер» (`accountant`) -- so nobody but her loses a
    button. The post «Бухгалтер» points at that same builtin bundle.
  * **Personal grants.** A person who holds `export_salary` only as a
    personal grant (his bundle does not hold it) gets `manage_pay_rates`
    granted beside it, for the same reason. A person who already carries
    `manage_pay_rates` in either array is left as he is: the CHECK
    `ck_workers_permission_overlap` forbids the same code in both.
  * **Personal revokes.** A person whose `export_salary` was revoked by hand
    while his bundle holds it would otherwise wake up with `manage_pay_rates`
    from the bundle seeded above -- writing the rates he cannot read. He gets
    `manage_pay_rates` revoked beside it, unless he holds it in either array.

Nothing is constrained, so nothing is repaired first. Every insert is
`ON CONFLICT DO NOTHING` and every update skips a row that already says the
same, so a second run adds nothing; each arm prints its count as a
«[МІГРАЦІЯ]» line.

**The downgrade** takes the right off every bundle and out of every person's
granted and revoked arrays, counted -- the image below knows no such code,
and the writes go back to `export_salary`, which every one of those people
still holds.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e4b8c2f6a917"
down_revision: str | Sequence[str] | None = "d7a2c4f9b631"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MANAGE_PAY_RATES = "manage_pay_rates"
EXPORT_SALARY = "export_salary"
# The one builtin bundle that pays by the rules and does not write them.
ACCOUNTANT = "accountant"

BUNDLE_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT DISTINCT rp.role_code, :right FROM role_permissions rp "
    "JOIN roles r ON r.code = rp.role_code "
    "WHERE rp.permission_code = :pays AND NOT (r.code = :accountant AND r.is_builtin) "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
GRANT_ARM = (
    "WITH stamped AS ("
    "UPDATE workers SET granted_permissions = "
    "array_append(granted_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:pays AS varchar)] "
    "AND NOT (granted_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT (revoked_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT EXISTS (SELECT 1 FROM role_permissions rp "
    "WHERE rp.role_code = workers.system_role AND rp.permission_code IN (:pays, :right)) "
    "RETURNING id"
    ") SELECT count(*) FROM stamped"
)
REVOKE_ARM = (
    "WITH stamped AS ("
    "UPDATE workers SET revoked_permissions = "
    "array_append(revoked_permissions, CAST(:right AS varchar)) "
    "WHERE revoked_permissions @> ARRAY[CAST(:pays AS varchar)] "
    "AND NOT (granted_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT (revoked_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND EXISTS (SELECT 1 FROM role_permissions rp "
    "WHERE rp.role_code = workers.system_role AND rp.permission_code = :right) "
    "RETURNING id"
    ") SELECT count(*) FROM stamped"
)

TAKE_FROM_BUNDLES = (
    "WITH gone AS ("
    "DELETE FROM role_permissions WHERE permission_code = :right RETURNING role_code"
    ") SELECT count(*) FROM gone"
)
TAKE_FROM_PEOPLE = (
    "WITH stripped AS ("
    "UPDATE workers SET "
    "granted_permissions = array_remove(granted_permissions, CAST(:right AS varchar)), "
    "revoked_permissions = array_remove(revoked_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:right AS varchar)] "
    "OR revoked_permissions @> ARRAY[CAST(:right AS varchar)] "
    "RETURNING id"
    ") SELECT count(*) FROM stripped"
)


def _count(conn, sql: str, params: dict) -> int:
    return int(conn.execute(sa.text(sql), params).scalar_one())


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(conn) -> None:
    """The whole upgrade over a connection rather than over `op`, so that
    `tests/test_manage_pay_rates.py` can rehearse it inside a savepoint.

    The bundles first: the revoke arm reads what they hold afterwards."""
    bundle = {"right": MANAGE_PAY_RATES, "pays": EXPORT_SALARY, "accountant": ACCOUNTANT}
    bundles = _count(conn, BUNDLE_ARM, bundle)
    print(
        f"[МІГРАЦІЯ] Наборів із «{EXPORT_SALARY}», що отримали «{MANAGE_PAY_RATES}» "
        f"(крім вбудованого «Бухгалтер»): {bundles}"
    )
    person = {"right": MANAGE_PAY_RATES, "pays": EXPORT_SALARY}
    granted = _count(conn, GRANT_ARM, person)
    print(
        f"[МІГРАЦІЯ] Людей з особистим «{EXPORT_SALARY}», що отримали «{MANAGE_PAY_RATES}»: "
        f"{granted}"
    )
    revoked = _count(conn, REVOKE_ARM, person)
    print(
        f"[МІГРАЦІЯ] Людей зі знятим «{EXPORT_SALARY}», яким знято й «{MANAGE_PAY_RATES}»: "
        f"{revoked}"
    )


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": MANAGE_PAY_RATES})
    people = _count(conn, TAKE_FROM_PEOPLE, {"right": MANAGE_PAY_RATES})
    print(
        f"[МІГРАЦІЯ] «{MANAGE_PAY_RATES}» знято з наборів: {bundles}; "
        f"з особистих прав людей: {people}"
    )
