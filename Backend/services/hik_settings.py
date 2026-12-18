"""The one row that says whether the Hik-Connect sync runs, and with what («ХК-1»).

The `merge_settings.py` shape: `hik_settings`, one row, `id = 1`. Not seeded by
the migration -- a missing row means what a fresh row means, the switch off --
so the two readers differ the same way merge_settings' do:

  * `get_settings` is get-or-seed, for the card's routes («ХК-3»). It may
    write, so it belongs inside a request's transaction.
  * `load` is what the reconciler calls every ten minutes and after every HR
    save: one SELECT, no write, and None when there is no row -- which the
    reconciler reads as «вимкнено», the same as a row with `enabled` false.

The keys are not here. They are secrets, they live in `.env` written by
`deploy.yml` from GitHub Secrets, and this module only says whether they are
present (`keys_configured`), never what they are. The department and the access
level are here because they are picks from the portal's live lists, and a
`.env` change recreates Postgres (`env-change-recreates-postgres`).

`access_level_id` is the level the portal shows on the picked department --
read from the portal every run, never chosen here (amendment I, H-1: access is
membership of the department that carries the level, and the ERP grants no
level of its own). It is the gate before anybody is added: a person in a
department without a level cannot open the door, so adding them would be a
«done» that is not. `archive_department_*` is where an archived person is moved
when the portal has no effective period (amendment D); the ERP never creates it
-- the owner does, and picks it here.
"""

import os

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.timeutils import now_kyiv
from database.models import AdminActionLog, HikSettings, Worker

# The action type every Hik-Connect journal line is written under. Not in
# COSMETIC_ACTIONS, so who changed the door's settings outlives every window.
JOURNAL_ACTION = "Hik-Connect"

APP_KEY_ENV = "HIK_APP_KEY"
SECRET_KEY_ENV = "HIK_SECRET_KEY"  # noqa: S105 — the variable's name, never its value
BASE_ENV = "HIK_API_BASE"

# The row's choices, in one place: the save's before/after, the card's shape
# and the reconciler's copy all read this list (amendment I, the lows).
FIELDS: tuple[str, ...] = (
    "enabled",
    "department_id",
    "department_name",
    "access_level_id",
    "access_level_name",
    "archive_department_id",
    "archive_department_name",
)

# What the card may set. The level is not among them: it is read from the picked
# department every run (amendment I, H-1), never chosen by hand.
CHOICES: tuple[str, ...] = tuple(
    name for name in FIELDS if name not in ("access_level_id", "access_level_name")
)


async def get_settings(db: AsyncSession) -> HikSettings:
    """The single settings row, created (switched off) if this database has none."""
    await db.execute(
        pg_insert(HikSettings).values(id=1).on_conflict_do_nothing(index_elements=["id"])
    )
    settings = await db.get(HikSettings, 1)
    assert settings is not None  # noqa: S101 — just inserted if it was missing
    return settings


async def load(db: AsyncSession) -> HikSettings | None:
    """The row as it stands, or None. A plain SELECT: the reconciler must not
    create a settings row nobody set."""
    return (await db.execute(select(HikSettings).where(HikSettings.id == 1))).scalar_one_or_none()


def _named(name: str | None, value: str | None) -> str:
    """How a pick reads in the journal: the portal's name, else its id, else a dash."""
    return name or value or "-"


async def set_settings(
    db: AsyncSession,
    *,
    enabled: bool,
    department_id: str | None,
    department_name: str | None,
    archive_department_id: str | None = None,
    archive_department_name: str | None = None,
    actor: Worker,
) -> dict:
    """Write the card's choices; journal the result under the person who chose.

    No level among them: the level is the department's, read by every run.

    No commit -- the route commits, as merge_settings' does, so the change and
    its journal line land together. An unchanged save writes nothing: the line
    is read later by somebody asking who switched the door on, and a dozen
    identical lines would bury the one that changed something.
    """
    settings = await get_settings(db)
    after = {
        "enabled": enabled,
        "department_id": department_id,
        "department_name": department_name,
        "archive_department_id": archive_department_id,
        "archive_department_name": archive_department_name,
    }
    if all(getattr(settings, name) == after[name] for name in CHOICES):
        return _answer(settings, changed=False)

    if settings.department_id != department_id:
        # The stored level was the old department's: until the next run reads
        # the new one, the card must not show a level nobody has seen on it.
        settings.access_level_id = None
        settings.access_level_name = None
    for name in CHOICES:
        setattr(settings, name, after[name])
    settings.updated_at = now_kyiv()
    settings.updated_by = actor.full_name

    state = "увімкнена" if enabled else "вимкнена"
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type=JOURNAL_ACTION,
            description=(
                f"Hik-Connect: налаштування - департамент "
                f"«{_named(department_name, department_id)}», архів "
                f"«{_named(archive_department_name, archive_department_id)}», "
                f"синхронізація {state}"
            ),
        )
    )
    return _answer(settings, changed=True)


def keys_configured() -> bool:
    """Whether both keys are present in the environment -- never their values.

    Read at call time, like `audio_pipeline.api_key`: tests set and clear the
    variables around themselves.
    """
    return bool(os.getenv(APP_KEY_ENV, "").strip() and os.getenv(SECRET_KEY_ENV, "").strip())


def as_dict(settings: HikSettings | None) -> dict:
    """The shape the card draws from; a missing row reads as a fresh one."""
    shape: dict = {name: getattr(settings, name, None) for name in FIELDS}
    shape["enabled"] = bool(shape["enabled"])
    updated_at = settings.updated_at if settings is not None else None
    shape["updated_at"] = updated_at.isoformat() if updated_at else None
    shape["updated_by"] = settings.updated_by if settings is not None else None
    shape["keys_configured"] = keys_configured()
    return shape


def _answer(settings: HikSettings, changed: bool) -> dict:
    return {**as_dict(settings), "changed": changed}
