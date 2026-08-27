"""«До заповнення» — the cards the office has not finished.

The owner, 27.08.2026: HR walks the shop with a list rather than opening sixty
cards to find the four with no telephone number. So this is that list, computed
rather than kept — there is no «is_complete» column and there must not be one,
because it would go stale the moment somebody edits a card from anywhere else.

What counts as missing is deliberately narrow. Every item here is something a
person can actually go and find out, and something a screen elsewhere is worse
without:

- «фото» — the whole point of the photograph batch; a roster of initials
  is a roster nobody recognises.
- «ПІБ» — fewer than two words. «Іван» is not a name that identifies anybody
  in a plant with three of them, and the payroll sheet prints it as it stands.
- «телефон» — the only way to reach somebody who has not come in.
- «табельний номер» — non-digits in it. The number doubles as the JWT
  subject, so a card with letters in it is a card that cannot log in.
- «оформлення» and «працює з» — the two office columns, and the reason
  this tab was asked for.

The last two are checked only for a caller who may see them at all. They ride
on EXPORT_SALARY exactly as they do in the roster payload (see
`admin_leaderboard.get_leaderboard_data`), so a foreman opening this list is
told about photographs and telephones and is not told, by omission, how his
colleagues are employed.

Archived people are not on it. Finishing the card of somebody who has left is
work that helps nobody, and «Працює з» for a leaver is a question the office
answered by letting them go.

Neither are two other groups, and for reasons that are not about tidiness:

- «стелс» — the whole point of `is_hidden` is that the person is not on the
  ordinary lists, and this route is open to every foreman. A worklist that
  named them would be the one screen the stealth does not cover.
- **cards this caller cannot edit** — the ladder (`admin_authority.can_manage`)
  decides, the same one the save enforces. A row that opens a card and then
  answers 403 is a task the person is being asked to fail at.
"""

from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Worker
from services.admin_authority import can_manage
from services.employment_dates import on_the_books
from services.photo_service import photo_versions

# The keys the frontend switches on. ASCII tags rather than the Ukrainian
# sentences, for the reason DomainError.code exists: a wording fix must not be
# a behaviour change.
FIELD_PHOTO = "photo"
FIELD_FULL_NAME = "full_name"
FIELD_PHONE = "phone"
FIELD_CODE = "unique_code"
FIELD_EMPLOYMENT = "employment_kind"
FIELD_SINCE = "employed_since"

# What each one is called on screen. Here rather than in the frontend because
# the same list is what a Telegram reminder would read out, and two copies of
# six Ukrainian words is two copies to keep in step.
FIELD_LABELS: dict[str, str] = {
    FIELD_PHOTO: "фото",
    FIELD_FULL_NAME: "ПІБ повністю",
    FIELD_PHONE: "телефон",
    FIELD_CODE: "табельний номер",
    FIELD_EMPLOYMENT: "оформлення",
    FIELD_SINCE: "працює з",
}


def missing_fields(worker: Worker, has_photo: bool, office: bool) -> list[str]:
    """Which of the six this card is short of, in the order they are drawn."""
    missing: list[str] = []
    if not has_photo:
        missing.append(FIELD_PHOTO)
    # split() with no argument collapses runs of whitespace, so «Іван  Петров»
    # is two words and «  Іван » is one -- which is the question being asked.
    if len((worker.full_name or "").split()) < 2:
        missing.append(FIELD_FULL_NAME)
    if not (worker.phone or "").strip():
        missing.append(FIELD_PHONE)
    if not (worker.unique_code or "").isdigit():
        missing.append(FIELD_CODE)
    if office:
        if not worker.employment_kind:
            missing.append(FIELD_EMPLOYMENT)
        if worker.employed_since is None:
            missing.append(FIELD_SINCE)
    return missing


async def list_incomplete_workers(
    db: AsyncSession, current_user: Worker, office: bool
) -> list[dict]:
    """Everyone with at least one blank, worst first.

    Sorted by how many blanks rather than by «посада → прізвище → id»: this is
    not a roster (invariant 28 is about those), it is a worklist, and the card
    missing four things is the one to open first. Ties keep the roster's own
    order so the list does not reshuffle itself between visits.
    """
    # `.isnot(True)` and never `== False`: `is_hidden` was added nullable, and
    # the legacy NULLs would drop every long-serving person from the list
    # (invariant 4).
    workers = (
        (
            await db.execute(
                select(Worker).where(
                    # `on_the_books`, so a hire entered for next Monday is on
                    # the list: their card is exactly the one with nothing in
                    # it yet, and waiting for their first day to ask for a
                    # photograph wastes the week HR has.
                    on_the_books(),
                    Worker.is_hidden.isnot(True),
                )
            )
        )
        .scalars()
        .all()
    )
    workers = [w for w in workers if can_manage(current_user, w)]
    # The roster's own helper, one query for the whole list: it selects the
    # version column and never the image, which is the whole reason the faces
    # live in a table of their own.
    versions = await photo_versions(db, [w.id for w in workers])

    rows = []
    for w in workers:
        missing = missing_fields(w, w.id in versions, office)
        if not missing:
            continue
        rows.append(
            {
                "id": w.id,
                "full_name": w.full_name,
                "unique_code": w.unique_code,
                "specialization": w.specialization or "",
                "missing": missing,
                # Shipped alongside so the list can draw a face for the
                # people who do have one -- the tab is mostly about those who
                # do not, and a column of initials would hide that.
                "photo_version": versions.get(w.id),
            }
        )
    rows.sort(key=lambda r: (-len(cast("list[str]", r["missing"])), r["full_name"], r["id"]))
    return rows
