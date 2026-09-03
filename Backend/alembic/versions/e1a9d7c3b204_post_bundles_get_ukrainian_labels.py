"""Post bundles get the Ukrainian label the column promises

Revision ID: e1a9d7c3b204
Revises: c7a4e18b6f92
Create Date: 2026-09-03

«Д1» created one hidden bundle per post and filled `roles.label_uk` with the
specialization's code. The reasoning written into the code was that a post's
code IS its display string — true for the rows a director types into the post
dictionary, «Стажер паяльщик» being one, and false for the seventeen seeded
ones, whose codes are English identifiers. `label_uk` is the column whose
entire contract is what a person reads, and it went to production holding
`solderer`, `handyman`, `trainee`.

It is read out loud in four places: the base-post line on the dossier's
«Права доступу» tab, the answer a password login renders as the new role,
the Telegram notice about a changed post, and the registration refusal that
names the post entered by password. Sixty-six people currently wear one of
the seventeen.

The repair translates through a snapshot of `ROLE_TRANSLATIONS` frozen into
this file rather than importing it. A data migration has to produce the same
result the day it runs and five years later; a dictionary the application
keeps editing is not a stable input.

Only rows still holding their post's bare code are touched, so a label a human
has since changed survives, and a second run changes nothing. Director-typed
Ukrainian codes translate to themselves and fall out of the update naturally.
"""

import sqlalchemy as sa

from alembic import op

revision = "e1a9d7c3b204"
down_revision = "c7a4e18b6f92"
branch_labels = None
depends_on = None

# Frozen 03.09.2026 from core.schemas.ROLE_TRANSLATIONS, all of it. Several
# entries translate job titles that live on `workers.specialization` without a
# dictionary row behind them, so no bundle will ever match them — copied anyway
# rather than filtered, so that this repair and `seed_post_bundle` cannot
# disagree about a post somebody adds later.
SEEDED_POST_LABELS = {
    "solderer": "Паяльник",
    "welder": "Зварник",
    "handyman": "Різноробочий",
    "packer": "Пакувальник",
    "preparator": "Препаратор",
    "feeder": "Фідер",
    "assembler": "Оператор позиції комплектування",
    "trainee": "Стажер",
    "connector_solderer": "Паяльник конекторів",
    "storekeeper": "Комірник",
    "student": "Студент",
    "senior_solderer": "Старший паяльник",
    "senior_welder": "Старший зварник",
    "group_leader": "Груп лідер",
    "industrial_engineer": "Індастріал інженер",
    "product_engineer": "Продукт інженер",
    "programmer": "Програміст",
    "shift_supervisor": "Керівник зміни",
    "director": "Директор",
    "worker": "Різноробочий",
    "sub_admin": "Бригадир",
    "super_admin": "Керівник",
    "hr": "HR-Менеджер",
}


def _post_bundles(bind):
    """Every post bundle beside the dictionary row it was created for.

    Joined on the code rather than on `specializations.default_role_code`: a
    post whose default has since been pointed elsewhere still owns the bundle
    named after its id, and that bundle still carries the wrong label.
    """
    if not bind.exec_driver_sql("SELECT to_regclass('public.roles') IS NOT NULL").scalar():
        return []
    has_flag = bind.exec_driver_sql(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'roles' AND column_name = 'is_post_base'"
    ).scalar()
    if not has_flag:
        return []
    return list(
        bind.execute(
            sa.text(
                "SELECT r.code AS role_code, r.label_uk, s.code AS spec_code "
                "FROM roles r JOIN specializations s ON r.code = 'post_' || s.id "
                "WHERE r.is_post_base ORDER BY s.id"
            )
        ).all()
    )


def _relabel(bind, wanted) -> int:
    """Write the labels in `wanted`, and say how many rows actually moved."""
    moved = 0
    for role_code, label in wanted:
        moved += bind.execute(
            sa.text("UPDATE roles SET label_uk = LEFT(:label, 60) WHERE code = :code").bindparams(
                label=label, code=role_code
            )
        ).rowcount
    return moved


def upgrade() -> None:
    bind = op.get_bind()
    rows = _post_bundles(bind)

    wanted = []
    for row in rows:
        # The guard, and the reason this is safe to re-run: a label somebody
        # has edited no longer equals the post's code and is left alone.
        if row.label_uk != row.spec_code:
            continue
        correct = SEEDED_POST_LABELS.get(row.spec_code, row.spec_code)
        if correct != row.label_uk:
            wanted.append((row.role_code, correct))

    moved = _relabel(bind, wanted)
    print(f"[МІГРАЦІЯ] Посадних наборів переназвано українською: {moved} з {len(rows)}")

    unknown = [
        r.spec_code
        for r in rows
        if r.label_uk == r.spec_code and r.spec_code not in SEEDED_POST_LABELS
    ]
    if unknown:
        # Not a failure: these are the codes a director typed in Ukrainian, and
        # for them the code IS the label. Printed so the deploy log distinguishes
        # «left alone deliberately» from «missed».
        print(f"[МІГРАЦІЯ] Посади з власною назвою (не чіпаємо): {', '.join(unknown)}")


def downgrade() -> None:
    """Put the codes back, so the pair round-trips exactly.

    Restores the defect on purpose — a downgrade returns the database to the
    shape the previous revision produced, and the previous revision produced
    labels holding codes.
    """
    bind = op.get_bind()
    rows = _post_bundles(bind)

    wanted = [
        (r.role_code, r.spec_code)
        for r in rows
        if r.label_uk == SEEDED_POST_LABELS.get(r.spec_code, r.spec_code)
        and r.label_uk != r.spec_code
    ]
    moved = _relabel(bind, wanted)
    print(f"[МІГРАЦІЯ] Посадним наборам повернено коди: {moved}")
