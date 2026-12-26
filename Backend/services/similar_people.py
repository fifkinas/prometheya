"""«ДЛ-1a» (P-159 D2–D5): the cards a typed name probably already has.

Registration and the card's rename both ask the same question before they
write — «is this person already in the system?» — and both answer it here, so
the form's early warning (`GET /admin/workers/similar`), the create refusal
and the rename refusal can never disagree about who counts as similar.

- `find_similar` loads every card once (the roster first, then the archive)
  and keeps the ones `core.person_match.similarity` answers for.
- `lock_name` serialises two registrars typing the same person at once: the
  advisory lock is keyed by the surname, taken before the read, held to the
  end of the transaction, so the second one reads the first one's card.
- `similar_refusal` is the 409 both writers raise. Its code stays
  `duplicate_name`, so a cached old client still gets its question; the body
  gains `matches`, the cards themselves. A hidden card is never one of them:
  it is answered by the sentence alone, which names nobody.
- `record_distinct_pair` is what an override («Це інша людина») leaves behind:
  the journal lines and, since «ДЛ-1b», the pair's `worker_distinct_pairs` row.

Nothing here blocks for good: father and son with one full name exist, so the
answer is a warning that names the people and a tick that goes past it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from core.errors import ConflictError
from core.person_match import Similarity, similarity, surname_key, tokens
from core.schemas import post_label
from core.stealth import is_unknown_to, stealth_mask
from core.timeutils import to_kyiv
from database.models import AdminActionLog, Worker, WorkerDistinctPair, WorkerJournalEntry
from services import worker_journal
from services.spec_order import spec_priority_map, worker_sort_key

# The refusal's tag. Unchanged from the exact-name check it replaced, because
# a panel cached before «ДЛ-1a» branches on it to ask its old question.
DUPLICATE_NAME = "duplicate_name"

# Said when every similar card is hidden: a sentence that names nobody.
UNNAMED_MATCH = "Схожа людина вже є в системі"


@dataclass(frozen=True)
class SimilarPerson:
    """One card the typed name resembles, with what the warning shows of it."""

    worker_id: int
    full_name: str
    unique_code: str
    specialization: str | None
    archived: bool
    archive_reason: str | None
    hidden: bool
    kind: Similarity
    registered_by: str | None = None
    registered_at: datetime | None = None


def _name_lock_key(full_name: str) -> str:
    return f"worker_name:{surname_key(full_name)}"


async def lock_name(db: AsyncSession, full_name: str) -> None:
    """Hold the surname's advisory lock to the end of this transaction.

    Taken BEFORE `find_similar` reads: two registrars entering «Коваленко»
    at the same second each read the table after the other's commit, never
    both before it. Keyed by the surname rather than the whole name, because
    the second registrar's spelling is exactly what differs (P-157).
    """
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(_name_lock_key(full_name)))))


async def find_similar(
    db: AsyncSession,
    full_name: str,
    *,
    viewer: Worker | None,
    exclude_id: int | None = None,
) -> list[SimilarPerson]:
    """Every card `full_name` resembles: on the roster first, then archived.

    Inside each half the people stand in the plant's one order,
    «посада → прізвище → id» (invariant 28) — how alike a name is never
    sorts a list.
    `exclude_id` is the card being renamed, which would otherwise match
    itself. The id of a card the viewer does not know excludes nobody, or one
    id in the plant would answer otherwise than all the rest («Ж-15c»).

    `viewer` is who reads the answer, and it is required so that no caller
    can forget it: the «Додав(ла)» line names the registrar, and a hidden
    registrar is «приховано» below the stealth gate (M2-21a), exactly as
    every other journal name is. The journal line keeps no actor id, so the
    mask goes by the stored name — the rule `core.stealth.StealthMask.name`
    already applies to an id-less name.
    """
    if len(tokens(full_name)) < 2:
        return []
    with db.no_autoflush:
        cards = (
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
        found: list[tuple[Worker, Similarity]] = []
        for card in cards:
            if card.id == exclude_id and not is_unknown_to(viewer, card):
                continue
            kind = similarity(full_name, str(card.full_name or ""))
            if kind is not None:
                found.append((card, kind))
        if not found:
            return []

        # Who registered each card and when: the earliest «registration» line
        # of its journal. The line's own text is withheld from a foreman
        # (`SENSITIVE_ACTION_TYPES`), so only the actor and the time travel.
        registered: dict[int, tuple[str, datetime]] = {}
        rows = await db.execute(
            select(
                WorkerJournalEntry.worker_id,
                WorkerJournalEntry.actor_name,
                WorkerJournalEntry.created_at,
            )
            .where(
                WorkerJournalEntry.worker_id.in_([card.id for card, _ in found]),
                WorkerJournalEntry.action_type == "registration",
            )
            .order_by(WorkerJournalEntry.created_at, WorkerJournalEntry.id)
        )
        for worker_id, actor_name, created_at in rows.all():
            if worker_id is not None and worker_id not in registered:
                registered[worker_id] = (actor_name, created_at)

        ranks = await spec_priority_map(db)
        mask = await stealth_mask(db, viewer)

    found.sort(key=lambda pair: (pair[0].archived_at is not None, worker_sort_key(ranks, pair[0])))
    people = []
    for card, kind in found:
        actor, at = registered.get(card.id, (None, None))
        people.append(
            SimilarPerson(
                worker_id=card.id,
                full_name=str(card.full_name),
                unique_code=str(card.unique_code),
                specialization=card.specialization,
                archived=card.archived_at is not None,
                archive_reason=card.archive_reason,
                # `is True`: a legacy NULL is a visible card (invariant 4).
                hidden=card.is_hidden is True,
                kind=kind,
                registered_by=mask.name(None, actor),
                registered_at=at,
            )
        )
    return people


def matches_payload(people: list[SimilarPerson]) -> list[dict[str, Any]]:
    """The cards as the form draws them. A hidden card is never among them."""
    return [
        {
            "id": person.worker_id,
            "full_name": person.full_name,
            "unique_code": person.unique_code,
            "post_label": post_label(person.specialization) if person.specialization else None,
            "archived": person.archived,
            "archive_reason": person.archive_reason,
            "kind": person.kind,
            "registered_by": person.registered_by,
            "registered_at": (
                to_kyiv(person.registered_at).isoformat() if person.registered_at else None
            ),
        }
        for person in people
        if not person.hidden
    ]


def similar_sentence(people: list[SimilarPerson]) -> str:
    """One Ukrainian sentence about the similar cards, naming only the visible.

    One exact match keeps the wording the exact-name check had,
    «… вже є в системі — табельний номер 014»: the number is the half a
    foreman acts on.
    """
    visible = [person for person in people if not person.hidden]
    if not visible:
        return UNNAMED_MATCH
    if len(visible) == 1:
        person = visible[0]
        if person.kind == "same":
            return f"«{person.full_name}» вже є в системі - табельний номер {person.unique_code}"
        return f"{UNNAMED_MATCH}: «{person.full_name}», табельний номер {person.unique_code}"
    listed = ", ".join(f"«{person.full_name}» (№ {person.unique_code})" for person in visible)
    return f"Схожі люди вже є в системі: {listed}"


def similar_refusal(people: list[SimilarPerson]) -> ConflictError:
    """The 409 a create or a rename raises while similar cards stand."""
    # `extra` is merged beside `detail` and `code` by the DomainError handler in main.py.
    return ConflictError(
        similar_sentence(people),
        code=DUPLICATE_NAME,
        extra={"matches": matches_payload(people)},
    )


def _override_sentence(act: Literal["create", "rename"], people: list[SimilarPerson]) -> str:
    visible = [person for person in people if not person.hidden]
    lead = "Додано" if act == "create" else "Перейменовано"
    if not visible:
        return f"{lead} попри схожість з іншою карткою"
    cards = ", ".join(f"№ {person.unique_code} «{person.full_name}»" for person in visible)
    word = "карткою" if len(visible) == 1 else "картками"
    return f"{lead} попри схожість із {word} {cards}"


async def record_distinct_pair(
    db: AsyncSession,
    *,
    worker_id: int,
    others: list[SimilarPerson],
    actor: Worker,
    act: Literal["create", "rename"],
) -> None:
    """The trace an override leaves: «Додано попри схожість із карткою № 014».

    Called when a create or a rename went past the warning with
    «Це інша людина». It writes the person's journal line and the plant-wide
    one, and since «ДЛ-1b» one `worker_distinct_pairs` row per pair — the
    smaller id first, inserted ON CONFLICT DO NOTHING (invariant 8) — so the
    standing list «Можливі дублі» (P-159 D9) does not raise the same pair
    again. All in the caller's transaction (no commit here).
    """
    if not others:
        return
    pairs = sorted(
        {
            (min(worker_id, other.worker_id), max(worker_id, other.worker_id))
            for other in others
            if other.worker_id != worker_id
        }
    )
    if pairs:
        await db.execute(
            pg_insert(WorkerDistinctPair)
            .values(
                [
                    {
                        "worker_a_id": a,
                        "worker_b_id": b,
                        "created_by_id": actor.id,
                        "created_by_name": str(actor.full_name or ""),
                    }
                    for a, b in pairs
                ]
            )
            .on_conflict_do_nothing(index_elements=["worker_a_id", "worker_b_id"])
        )
    sentence = _override_sentence(act, others)
    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Реєстрація" if act == "create" else "Профіль",
            description=sentence,
            # The card created or renamed; the words name only the similar ones.
            subject_worker_id=worker_id,
        )
    )
    worker_journal.record(
        db,
        worker_id=worker_id,
        actor_name=str(actor.full_name),
        action_type="other",
        details=sentence,
    )
