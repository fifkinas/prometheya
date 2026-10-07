"""The post dictionary's labels, cached for synchronous readers.

Since f3b8d2c6a917 a specialization is two things: an English slug in `code`
(the only form the database stores, stamped into attendance and payroll rows)
and the Ukrainian in `label_uk` (the only form a person reads). Everything
that renders a post — `core.schemas.post_label`, the salary report, the
rosters — needs slug→label, and most of those readers are synchronous
formatting code with no session to hand.

Same shape and the same guarantees as `core.role_registry`, one size smaller:

- the cache never empties itself on a failed read — a database hiccup must
  not turn every roster into raw slugs for the length of one request;
- an empty cache falls back to `ROLE_TRANSLATIONS`, the shipped map of the
  seeded codes, so a fresh process is degraded only for the director-typed
  posts and only until the first refresh;
- refreshed after every dictionary write (`services/admin_posts`) and on the
  same 60 s timer that refreshes roles, which is what bounds staleness for
  `auth_bot.py` — a separate process that sees none of the writes.

**One backend replica**, like the role cache: per-process dict, no
cross-process invalidation beyond the timer.

Since «Л-2a» (07.10.2026) the same read also keeps what a senior's reach is
computed from — each post's group, the rank of its base bundle and its
trainee facts (`SpecFacts`). `foreman_service.reach_of` is synchronous and
answers check-session and the print gate before either queries, so the rule
«a post leads the posts of its group that stand below it» has to be answerable
from memory. The rank is read in the same select rather than through
`role_registry.role_rank`, because a post's bundle (`post_<id>`) is the post's
and the two caches are refreshed by different writers.
"""

import time
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger

SPEC_CACHE_TTL_SECONDS = 60


@dataclass(frozen=True)
class SpecFacts:
    """One row of «Довідник посад», as much of it as the reach rule reads."""

    label_uk: str
    group_code: str | None
    default_role_code: str
    # The base bundle's rank; 0 when the bundle row is missing, which only a
    # half-written dictionary has — and rank 0 leads nobody, which is the
    # safe answer for a post whose rights are unknown.
    rank: int
    is_trainee: bool
    trainee_next_posts: tuple[str, ...]


# Ukrainian first, the Russian-only letters after: a director's keyboard
# produces either. Lossy by design — the slug is an identifier, the label
# keeps the spelling. The migration f3b8d2c6a917 carries its own frozen copy
# (a data migration may not read a table the application keeps editing);
# THIS one is the live rule for new posts.
_TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    "ё": "e",
    "ъ": "",
    "ы": "y",
    "э": "e",
}

_LABELS: dict[str, str] = {}
_FACTS: dict[str, SpecFacts] = {}
_LOADED_AT: float = 0.0


def slugify_post_code(name: str) -> str:
    """`ck_specializations_code_slug`-clean slug for a typed Ukrainian name.

    Empty in, empty out — the caller decides what refusing an unnameable post
    sounds like; collisions are also the caller's to resolve (suffixing needs
    the dictionary, and this function deliberately has no session).
    """
    out: list[str] = []
    for ch in name.lower():
        if ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch.isascii() and (ch.isalnum() or ch == "_"):
            out.append(ch)
        else:
            out.append("_")
    slug = "".join(out)
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug.strip("_")


def spec_labels() -> dict[str, str]:
    """slug → Ukrainian label, as last successfully read. May be empty."""
    return _LABELS


def spec_label(code: str) -> str | None:
    """The dictionary's label for one code, or None when it holds no row."""
    return _LABELS.get(code)


def spec_facts() -> dict[str, SpecFacts]:
    """slug → the post's group, rank and trainee facts. May be empty."""
    return _FACTS


def reset_specs() -> None:
    """Test hook: forget the cache, as a fresh process would start."""
    global _LABELS, _FACTS, _LOADED_AT
    _LABELS = {}
    _FACTS = {}
    _LOADED_AT = 0.0


async def read_spec_facts(db: AsyncSession) -> dict[str, SpecFacts]:
    """The dictionary read straight from the database, the cache untouched.

    For a caller that must not answer from a snapshot another replica may not
    have refreshed yet — the group leader's roster («Х-6») is the whole
    dictionary minus the led groups, so one stale row moves a person between
    two rosters. Raises on a failed read; `refresh_specs` is the forgiving one.
    """
    from database.models import Role, Specialization

    rows = (
        await db.execute(
            select(
                Specialization.code,
                Specialization.label_uk,
                Specialization.group_code,
                Specialization.default_role_code,
                Specialization.is_trainee,
                Specialization.trainee_next_posts,
                Role.rank,
            ).outerjoin(Role, Role.code == Specialization.default_role_code)
        )
    ).all()
    return {
        row.code: SpecFacts(
            label_uk=row.label_uk,
            group_code=row.group_code,
            default_role_code=row.default_role_code,
            rank=int(row.rank or 0),
            is_trainee=bool(row.is_trainee),
            trainee_next_posts=tuple(row.trainee_next_posts or ()),
        )
        for row in rows
    }


async def refresh_specs(db: AsyncSession) -> dict[str, str]:
    """Reload the cache. A failed read keeps the previous snapshot."""
    global _LABELS, _FACTS, _LOADED_AT

    try:
        facts = await read_spec_facts(db)
    except Exception as e:
        logger.error(f"[ПОСАДИ] Не вдалося прочитати довідник посад: {e}", exc_info=True)
        return _LABELS

    _FACTS = facts
    _LABELS = {code: fact.label_uk for code, fact in facts.items()}
    _LOADED_AT = time.monotonic()
    return _LABELS


async def ensure_specs_fresh(
    db: AsyncSession, ttl_seconds: float = SPEC_CACHE_TTL_SECONDS
) -> dict[str, str]:
    """Reload only when stale — for processes without the scheduler's timer."""
    if _LABELS and (time.monotonic() - _LOADED_AT) < ttl_seconds:
        return _LABELS
    return await refresh_specs(db)
