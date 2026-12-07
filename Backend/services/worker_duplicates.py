"""«ДЛ-1c» (P-159 D9, amendment 2 S1–S3): the standing list «Можливі дублі».

Three reads and two writes behind `merge_workers`, the read side of the merge
in `services/worker_merge.py`:

- `open_pairs` — every pair `core.person_match.similarity` answers for among
  the cards on the roster, minus the pairs somebody marked as two people
  (`worker_distinct_pairs`), plus each card archived as «Дубль реєстрації»
  with its best match on the roster (or none). The matcher over the whole
  roster is pure and runs through `asyncio.to_thread` (invariant 21); it
  buckets the cards by surname and initial, so 1 000 cards compare in well
  under a second instead of half a million calls.
- `distinct_pairs` — the pairs marked as two people, who marked them and when.
- `removals` — the tombstones, newest first, each with the removed card's
  phone and e-mail (A7): a record nobody can open is no record.
- `mark_distinct` / `unmark_distinct` — «Це різні люди» and «Зняти позначку».

Every list passes the reader's stealth mask: a pair with a hidden card in it is
not shown to a reader who may not see that card, and a hidden registrar's or
remover's name is «приховано». People stand in the plant's one order,
«посада → прізвище → id» (invariant 28).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from core.errors import NotFoundError, ValidationError
from core.person_match import Similarity, similarity, tokens
from core.schemas import post_label
from core.stealth import StealthMask, sees_hidden, stealth_mask
from core.timeutils import to_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    PrintLog,
    StageEvent,
    Worker,
    WorkerDistinctPair,
    WorkerJournalEntry,
    WorkerRemoval,
    WorkLog,
)
from services import worker_journal
from services.admin_authority import assert_can_manage, can_manage, has_full_authority
from services.spec_order import spec_priority_map, worker_sort_key

# The verdict in words, as S1 draws it.
VERDICT: dict[str, str] = {"same": "однакове ім’я", "likely": "схоже ім’я"}

NOT_FOUND = "Співробітника не знайдено"
SAME_CARD = "Це одна й та сама картка"

# The fuzzy surname rule's floor (`core.person_match._FUZZY_SURNAME_MIN`):
# below it only the surname itself is a bucket key.
_FUZZY_MIN = 5


# --------------------------------------------------------------------------
# The matcher (pure)
# --------------------------------------------------------------------------


def _deletions(word: str) -> set[str]:
    return {word[:i] + word[i + 1 :] for i in range(len(word))}


def _keys(name: str) -> set[tuple[str, ...]]:
    """Every bucket a name falls in; two names that may be similar share one.

    `same` needs the same set of words. `likely` needs a surname equal or one
    edit apart and the same given-name initial, in either word order — so the
    keys are (surname or one of its one-letter deletions, initial) for both
    orders. One edit apart means equal, one a deletion of the other, or both
    sharing a deletion; the deletion keys catch all three. A superset is fine:
    `similarity` confirms every candidate.
    """
    words = tokens(name)
    if len(words) < 2:
        return set()
    keys: set[tuple[str, ...]] = {("set", *sorted(set(words)))}
    for surname, given in ((words[0], words[1]), (words[1], words[0])):
        initial = given[0]
        keys.add(("s", surname, initial))
        if len(surname) >= _FUZZY_MIN:
            for short in _deletions(surname):
                keys.add(("s", short, initial))
    return keys


def similar_pairs(names: dict[int, str]) -> dict[tuple[int, int], Similarity]:
    """Every pair of ids whose names `similarity` answers for, smaller id first.

    Pure and synchronous: the caller runs it through `asyncio.to_thread`.
    """
    buckets: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for worker_id, name in names.items():
        for key in _keys(name):
            buckets[key].append(worker_id)
    candidates: set[tuple[int, int]] = set()
    for ids in buckets.values():
        if len(ids) < 2:
            continue
        ordered = sorted(ids)
        for i, a in enumerate(ordered):
            for b in ordered[i + 1 :]:
                candidates.add((a, b))
    found: dict[tuple[int, int], Similarity] = {}
    for a, b in candidates:
        kind = similarity(names[a], names[b])
        if kind is not None:
            found[(a, b)] = kind
    return found


def best_matches(
    archived: dict[int, str], live: dict[int, str], marked: set[tuple[int, int]]
) -> dict[int, tuple[int, Similarity] | None]:
    """For each archived duplicate, the live card it most resembles, or None.

    `same` over `likely`, then the smaller id; a pair marked as two people is
    no match. Pure: the caller runs it through `asyncio.to_thread`.
    """
    buckets: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for worker_id, name in live.items():
        for key in _keys(name):
            buckets[key].append(worker_id)
    out: dict[int, tuple[int, Similarity] | None] = {}
    for card_id, name in archived.items():
        candidates = {w for key in _keys(name) for w in buckets.get(key, ())}
        best: tuple[tuple[int, int], int, Similarity] | None = None
        for worker_id in candidates:
            if (min(worker_id, card_id), max(worker_id, card_id)) in marked:
                continue
            kind = similarity(name, live[worker_id])
            if kind is None:
                continue
            rank = (0 if kind == "same" else 1, worker_id)
            if best is None or rank < best[0]:
                best = (rank, worker_id, kind)
        out[card_id] = (best[1], best[2]) if best is not None else None
    return out


# --------------------------------------------------------------------------
# Reading the cards
# --------------------------------------------------------------------------


@dataclass
class _Roster:
    cards: dict[int, Worker]
    ranks: dict[str, int]
    mask: StealthMask
    sees: bool


async def _roster(db: AsyncSession, viewer: Worker) -> _Roster:
    with db.no_autoflush:
        rows = (
            (
                await db.execute(
                    select(Worker).options(
                        load_only(
                            Worker.id,
                            Worker.full_name,
                            Worker.unique_code,
                            Worker.specialization,
                            Worker.system_role,
                            Worker.archived_at,
                            Worker.archive_reason,
                            Worker.is_hidden,
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        ranks = await spec_priority_map(db)
        mask = await stealth_mask(db, viewer)
    return _Roster({w.id: w for w in rows}, ranks, mask, sees_hidden(viewer))


def _visible(roster: _Roster, worker_id: int, viewer: Worker) -> bool:
    card = roster.cards.get(worker_id)
    if card is None:
        return False
    # `is True`: a legacy NULL is a visible card (invariant 4).
    return roster.sees or card.is_hidden is not True or card.id == viewer.id


def _offerable(roster: _Roster, worker_id: int, viewer: Worker) -> bool:
    """Visible AND within the viewer's ladder -- a card the merge can take."""
    return _visible(roster, worker_id, viewer) and can_manage(viewer, roster.cards[worker_id])


def _reads_removed_contacts(viewer: Worker, card: dict[str, Any]) -> bool:
    """«ДЛ-2»: the removed card's phone and e-mail go to whoever could read
    them on the live card -- the ladder of `admin_people.get_worker_contacts`,
    asked of the stored role. A plan with no role is unreadable below full
    authority: the ladder cannot be asked, so it is not guessed."""
    role = card.get("system_role")
    if not role:
        return has_full_authority(viewer)
    # A transient stand-in, never added to the session: `can_manage` reads
    # only the id and the role. A removed id is never issued again, so it
    # cannot be the viewer's own.
    return can_manage(viewer, Worker(id=card.get("id"), system_role=role))


async def _counts(db: AsyncSession, model: Any, ids: Iterable[int]) -> dict[int, int]:
    wanted = list(ids)
    if not wanted:
        return {}
    rows = await db.execute(
        select(model.worker_id, func.count())
        .where(model.worker_id.in_(wanted))
        .group_by(model.worker_id)
    )
    return {worker_id: int(n) for worker_id, n in rows.all()}


async def _registered(
    db: AsyncSession, ids: Iterable[int], mask: StealthMask
) -> dict[int, tuple[str | None, datetime]]:
    wanted = list(ids)
    if not wanted:
        return {}
    rows = await db.execute(
        select(
            WorkerJournalEntry.worker_id,
            WorkerJournalEntry.actor_name,
            WorkerJournalEntry.created_at,
        )
        .where(
            WorkerJournalEntry.worker_id.in_(wanted),
            WorkerJournalEntry.action_type == "registration",
        )
        .order_by(WorkerJournalEntry.created_at, WorkerJournalEntry.id)
    )
    out: dict[int, tuple[str | None, datetime]] = {}
    for worker_id, actor, at in rows.all():
        if worker_id is not None and worker_id not in out:
            out[worker_id] = (mask.name(None, actor), at)
    return out


def _number(card: Worker) -> str:
    return (card.unique_code or "").strip() or str(card.id)


def _iso(value: datetime | None) -> str | None:
    return to_kyiv(value).isoformat() if value is not None else None


# --------------------------------------------------------------------------
# S1 block 1: the open pairs
# --------------------------------------------------------------------------


async def open_pairs(db: AsyncSession, viewer: Worker) -> list[dict[str, Any]]:
    """S1's first block: pairs to look at, each with the card offered to stay."""
    roster = await _roster(db, viewer)
    live = {
        worker_id: str(card.full_name or "")
        for worker_id, card in roster.cards.items()
        if card.archived_at is None
    }
    marked = {
        (a, b)
        for a, b in (
            await db.execute(select(WorkerDistinctPair.worker_a_id, WorkerDistinctPair.worker_b_id))
        ).all()
    }
    found = await asyncio.to_thread(similar_pairs, live)
    pairs: list[tuple[int, int | None, Similarity | None]] = [
        (a, b, kind) for (a, b), kind in found.items() if (a, b) not in marked
    ]

    archived = {
        worker_id: str(card.full_name or "")
        for worker_id, card in roster.cards.items()
        if card.archived_at is not None and card.archive_reason == "duplicate"
    }
    matches = await asyncio.to_thread(best_matches, archived, live, marked)
    for card_id, match in matches.items():
        if match is None:
            pairs.append((card_id, None, None))
        else:
            pairs.append((card_id, match[0], match[1]))

    # «ДЛ-2»: a pair is offered only when the viewer passes the ladder on BOTH
    # cards -- the merge would answer anything else with a 403, and a list
    # must not offer a card the save refuses (`can_manage`, «До заповнення»).
    pairs = [
        (a, b, kind)
        for a, b, kind in pairs
        if _offerable(roster, a, viewer) and (b is None or _offerable(roster, b, viewer))
    ]
    ids = {a for a, _, _ in pairs} | {b for _, b, _ in pairs if b is not None}
    marks = await _counts(db, Attendance, ids)
    output: dict[int, int] = defaultdict(int)
    for model in (StageEvent, WorkLog, PrintLog):
        for worker_id, n in (await _counts(db, model, ids)).items():
            output[worker_id] += n
    registered = await _registered(db, ids, roster.mask)

    def card_of(worker_id: int) -> dict[str, Any]:
        card = roster.cards[worker_id]
        by, at = registered.get(worker_id, (None, None))
        return {
            "id": card.id,
            "full_name": str(card.full_name or ""),
            "number": _number(card),
            "post_label": post_label(card.specialization) if card.specialization else None,
            "archived": card.archived_at is not None,
            "archive_reason": card.archive_reason,
            "registered_by": by,
            "registered_at": _iso(at),
            "marks": marks.get(worker_id, 0),
            "output": output.get(worker_id, 0),
        }

    def history(worker_id: int) -> int:
        return marks.get(worker_id, 0) + output.get(worker_id, 0)

    def kept_of(a: int, b: int) -> int:
        a_archived = roster.cards[a].archived_at is not None
        b_archived = roster.cards[b].archived_at is not None
        if a_archived != b_archived:
            return b if a_archived else a
        if history(a) != history(b):
            return a if history(a) > history(b) else b
        return min(a, b)

    out: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for a, b, kind in pairs:
        entry: dict[str, Any]
        order: tuple[Any, ...]
        if b is None:
            entry = {
                "key": f"{a}",
                "kind": None,
                "verdict": None,
                "suggested_kept_id": None,
                "cards": [card_of(a)],
            }
            order = (worker_sort_key(roster.ranks, roster.cards[a]),)
        else:
            kept = kept_of(a, b)
            other = b if kept == a else a
            entry = {
                "key": f"{min(a, b)}-{max(a, b)}",
                "kind": kind,
                "verdict": VERDICT[str(kind)],
                "suggested_kept_id": kept,
                "cards": [card_of(kept), card_of(other)],
            }
            order = (
                worker_sort_key(roster.ranks, roster.cards[kept]),
                worker_sort_key(roster.ranks, roster.cards[other]),
            )
        out.append((order, entry))
    out.sort(key=lambda item: item[0])
    return [entry for _, entry in out]


# --------------------------------------------------------------------------
# S1 block 2: the pairs marked as two people
# --------------------------------------------------------------------------


async def distinct_pairs(db: AsyncSession, viewer: Worker) -> list[dict[str, Any]]:
    roster = await _roster(db, viewer)
    rows = (await db.execute(select(WorkerDistinctPair))).scalars().all()
    out: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for row in rows:
        a, b = row.worker_a_id, row.worker_b_id
        if not (_visible(roster, a, viewer) and _visible(roster, b, viewer)):
            continue
        cards = sorted(
            (roster.cards[a], roster.cards[b]), key=lambda c: worker_sort_key(roster.ranks, c)
        )
        out.append(
            (
                tuple(worker_sort_key(roster.ranks, c) for c in cards),
                {
                    "a": a,
                    "b": b,
                    "cards": [
                        {
                            "id": c.id,
                            "full_name": str(c.full_name or ""),
                            "number": _number(c),
                            "archived": c.archived_at is not None,
                        }
                        for c in cards
                    ],
                    "marked_by": roster.mask.name(row.created_by_id, row.created_by_name) or None,
                    "marked_at": _iso(row.created_at),
                },
            )
        )
    out.sort(key=lambda item: item[0])
    return [entry for _, entry in out]


# --------------------------------------------------------------------------
# S1 block 3: the tombstones
# --------------------------------------------------------------------------


async def removals(db: AsyncSession, viewer: Worker) -> list[dict[str, Any]]:
    """The cards that are gone, newest first, with their phone and e-mail (A7).

    The record never held a secret (E6); this read passes on only the names,
    the number and the two contact fields — nothing of `sign_in` but nothing
    of a hash either. Since «ДЛ-2» the phone and the e-mail are null for a
    viewer the ladder keeps below the removed card's stored role
    (`_reads_removed_contacts`); the rest of the row stays.
    """
    roster = await _roster(db, viewer)
    rows = (
        (
            await db.execute(
                select(WorkerRemoval).order_by(
                    WorkerRemoval.removed_at.desc(), WorkerRemoval.id.desc()
                )
            )
        )
        .scalars()
        .all()
    )
    out = []
    for row in rows:
        plan = row.plan or {}
        card = plan.get("card") or {}
        if card.get("is_hidden") is True and not roster.sees:
            continue
        kept = None
        if row.kept_worker_id is not None and _visible(roster, row.kept_worker_id, viewer):
            kept_card = roster.cards[row.kept_worker_id]
            kept = {
                "id": kept_card.id,
                "full_name": str(kept_card.full_name or ""),
                "number": _number(kept_card),
            }
        elif row.kept_worker_id is not None:
            # A hidden kept card: the row would name it by its link.
            continue
        readable = _reads_removed_contacts(viewer, card)
        out.append(
            {
                "id": row.id,
                "kind": row.kind,
                "removed_at": _iso(row.removed_at),
                "removed_by": roster.mask.name(row.removed_by_id, row.removed_by_name) or None,
                "full_name": row.full_name,
                "number": plan.get("number") or row.unique_code,
                "kept": kept,
                "phone": card.get("phone") if readable else None,
                "email": card.get("email") if readable else None,
            }
        )
    return out


# --------------------------------------------------------------------------
# «Це різні люди» and «Зняти позначку»
# --------------------------------------------------------------------------


async def _pair_cards(db: AsyncSession, a: int, b: int, viewer: Worker) -> tuple[Worker, Worker]:
    if a == b:
        raise ValidationError(SAME_CARD)
    cards = {
        w.id: w
        for w in (await db.execute(select(Worker).where(Worker.id.in_([a, b])))).scalars().all()
    }
    for worker_id in (a, b):
        card = cards.get(worker_id)
        if card is None or (
            card.is_hidden is True and not sees_hidden(viewer) and card.id != viewer.id
        ):
            raise NotFoundError(NOT_FOUND)
    # The same ladder the merge preview and the removal stand on: a pair the
    # actor may not merge is not his to mark «different people» either, or a
    # foreman could hide his superiors' duplicate from those who may merge it.
    for worker_id in (a, b):
        assert_can_manage(viewer, cards[worker_id])
    first, second = sorted((a, b))
    return cards[first], cards[second]


def _pair_words(first: Worker, second: Worker) -> str:
    return f"№ {_number(first)} «{first.full_name}» і № {_number(second)} «{second.full_name}»"


async def mark_distinct(db: AsyncSession, a: int, b: int, actor: Worker) -> None:
    """«Це різні люди»: the pair's row, smaller id first, ON CONFLICT (invariant 8). No commit."""
    first, second = await _pair_cards(db, a, b, actor)
    await db.execute(
        pg_insert(WorkerDistinctPair)
        .values(
            worker_a_id=first.id,
            worker_b_id=second.id,
            created_by_id=actor.id,
            created_by_name=str(actor.full_name or ""),
        )
        .on_conflict_do_nothing(index_elements=["worker_a_id", "worker_b_id"])
    )
    sentence = f"Позначено як різних людей: {_pair_words(first, second)}"
    _journal(db, actor, sentence, first, second)


async def unmark_distinct(db: AsyncSession, a: int, b: int, actor: Worker) -> bool:
    """«Зняти позначку»: the pair may come back to the open list. No commit."""
    first, second = await _pair_cards(db, a, b, actor)
    result = await db.execute(
        delete(WorkerDistinctPair).where(
            WorkerDistinctPair.worker_a_id == first.id,
            WorkerDistinctPair.worker_b_id == second.id,
        )
    )
    gone = bool(getattr(result, "rowcount", 0))
    if gone:
        sentence = f"Знято позначку «різні люди»: {_pair_words(first, second)}"
        _journal(db, actor, sentence, first, second)
    return gone


def _journal(db: AsyncSession, actor: Worker, sentence: str, *cards: Worker) -> None:
    db.add(AdminActionLog(admin_name=actor.full_name, action_type="Профіль", description=sentence))
    for card in cards:
        worker_journal.record(
            db,
            worker_id=card.id,
            actor_name=str(actor.full_name),
            action_type="other",
            details=sentence,
        )
