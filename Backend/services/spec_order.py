"""The canonical order of people: «посада → прізвище → id».

One comparator for the whole system, and `sort_workers` is it. The owner,
22.08.2026: «ЛЮДИ НЕ ДОЛЖНЫ ПЕРЕМЕЩАТЬСЯ В СПИСКЕ». Nothing that changes
during a working day may enter a sort key — not attendance, not output, not
whether somebody flagged a conflict. Rank comes from the dictionary the
director drag-orders in «Довідник посад».

Before this module three hand-copied label-keyed priority dicts (the live
board and salary sort in director_service, the sheet sort in excel_service,
plus a frontend copy in lib/roles.ts) had already drifted apart. Now the
`specializations.display_order` column is the single ordering, with one
fixed prefix pinned here — see _MANAGEMENT_HEAD for what is in it and why.
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ROLE_TRANSLATIONS
from database.models import Specialization, Worker

# The fixed prefix of every roster, timesheet and report, in the order the
# plant reads it. Most of these are management codes rather than dictionary
# posts and may never enter the dictionary at all
# (admin_service.MANAGEMENT_SPECIALIZATIONS), so their rank has nowhere else to
# come from. 'director' and 'shift_supervisor' are no longer bundles at all
# since e5b2c8a41f36 — they survive here purely as the job titles four people
# hold, and dropping them would sink those four to UNKNOWN_ORDER, below every
# worker in the plant. Two entries are different, both by owner instruction of
# 22.08.2026:
#
# «Програміст» IS an ordinary dictionary post — seeded into `specializations`,
# assignable like any other. Only its RANK is pinned, which is exactly what
# «завжди на самому верху» means: the director may drag the row anywhere in the
# dictionary and it still reads first everywhere a person is listed. The
# setdefault below is what makes that hold.
#
# `hr` was simply missing. Absent here and kept out of the dictionary, it fell
# through to UNKNOWN_ORDER and sank below every worker in the plant — the same
# defect as management being nailed to the top, pointed the other way.
_MANAGEMENT_HEAD = {
    "programmer": 1,
    "director": 2,
    "super_admin": 3,
    "shift_supervisor": 4,
    "sub_admin": 5,
    "hr": 6,
}

# Dictionary posts sort after the management heads whatever their position:
# a drag to the very top gives display_order 1, which must still rank below
# the four heads.
DICT_ORDER_BASE = 100

# Specs the dictionary does not know (free text) sink to the end — the same
# place the old `.get(x, 99)` sent them.
UNKNOWN_ORDER = 9999

# The Ukrainian alphabet in its own order. Python compares strings by code
# point and the Cyrillic block was laid out for Russian, so «ґ», «є», «і» and
# «ї» all sit ABOVE «я»: every surname starting with one of them sorted after
# every other surname in the plant, in every sheet and every roster. The
# frontend has ICU and says localeCompare(_, 'uk'); the server has to spell the
# order out, and both must agree or a sheet and a screen disagree about the
# same list of people.
_UK_ALPHABET = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"
_UK_RANK = {ch: i for i, ch in enumerate(_UK_ALPHABET)}

# Separators inside a name («Дар'я», «Кузьмич-Оврам»): skipped rather than
# ranked, so a hyphen cannot push a name above a letter. Two people whose names
# differ only by one then tie and fall through to the id, which is fine — what
# must never happen is that they swap places between two reads.
_NAME_SEPARATORS = frozenset("'\u2019\u02bc- ")

# Anything outside the alphabet (latin, digits, a stray Russian «ы») sorts
# after every Ukrainian letter, keeping its own relative order.
_NON_ALPHABET_BASE = len(_UK_ALPHABET)


def name_sort_key(name: str | None) -> str:
    """A name as Ukrainian alphabetical order sees it.

    A plain string rather than a tuple of ranks so that pandas can sort by it
    too: the salary sheet and the live board order people by name as well, and
    a helper only Python could use would have left those two on the code-point
    order this function exists to replace. Six hex digits per character, so
    lexicographic comparison of the result IS numeric comparison of the ranks.
    """
    parts: list[str] = []
    for ch in (name or "").casefold():
        if ch in _NAME_SEPARATORS:
            continue
        rank = _UK_RANK.get(ch)
        parts.append(f"{rank:06x}" if rank is not None else f"{_NON_ALPHABET_BASE + ord(ch):06x}")
    return "".join(parts)


def spec_rank(ranks: dict[str, int], worker: Worker) -> int:
    """The rank of one person, by post first and by bundle only as a fallback.

    The two columns drift: `specialization` is the post and `system_role` is
    the permission bundle, and a management account may carry its identity in
    either (get_allowed_workers reads both for the same reason). A director
    whose post was never filled in used to fall through to UNKNOWN_ORDER and
    sink below every worker in the plant.

    The fallback is deliberately narrow — only when the post has no rank at
    all. Taking the better of the two would lift the one solderer who also
    holds the foreman bundle out of the solderers, and he is a solderer.
    """
    # str() around plain attribute reads: database.models still uses the legacy
    # Column[...] declarative style, so annotating the parameter as `Worker` is
    # what makes mypy read `worker.specialization` as a Column rather than a
    # string. At runtime these are ordinary values and the calls cost nothing.
    by_post = ranks.get(str(worker.specialization or ""))
    if by_post is not None:
        return by_post
    return ranks.get(str(worker.system_role or ""), UNKNOWN_ORDER)


def worker_sort_key(ranks: dict[str, int], worker: Worker) -> tuple[int, str, int]:
    """«Посада → прізвище → id», given an already-built rank map.

    Separate from `sort_workers` for the one caller that needs the map anyway
    (admin_service.get_leaderboard_data ships the rank to the frontend), so it
    does not query the dictionary twice for the same list.

    `id` is the last word deliberately: two people can share a post AND a name
    — ix_workers_full_name_lower is not unique on purpose — and without it
    those two rows would swap places on whatever order Postgres felt like
    returning, which is exactly the complaint this module answers.
    """
    return (spec_rank(ranks, worker), name_sort_key(str(worker.full_name or "")), int(worker.id))


async def sort_workers(db: AsyncSession, workers: Iterable[Worker]) -> list[Worker]:
    """The canonical order. Every roster query ends here rather than in its own
    ORDER BY: rank is computed from the dictionary, not stored on the row."""
    ranks = await spec_priority_map(db)
    return sorted(workers, key=lambda w: worker_sort_key(ranks, w))


async def spec_priority_map(db: AsyncSession) -> dict[str, int]:
    """Rank keyed by BOTH the stored code and its Ukrainian label.

    Two key spaces because the callers live in two worlds:
    workers.specialization holds codes, while report DataFrames and the live
    board hold translated labels. Consumers read `.get(x, UNKNOWN_ORDER)`.
    """
    ranks: dict[str, int] = {}
    for code, rank in _MANAGEMENT_HEAD.items():
        ranks[code] = rank
        ranks[ROLE_TRANSLATIONS.get(code, code)] = rank

    rows = await db.execute(
        select(Specialization.code, Specialization.label_uk, Specialization.display_order)
    )
    for code, label, order in rows.all():
        rank = DICT_ORDER_BASE + (order if order is not None else UNKNOWN_ORDER)
        # setdefault: a dictionary post must never shadow a management head
        # («Бригадир» as free text cannot outrank the real one).
        ranks.setdefault(code, rank)
        # The label space now comes from label_uk (f3b8d2c6a917); the
        # ROLE_TRANSLATIONS entry stays as well — historic DataFrames built
        # before a rename still carry the old translation.
        ranks.setdefault(label, rank)
        ranks.setdefault(ROLE_TRANSLATIONS.get(code, code), rank)
    return ranks
