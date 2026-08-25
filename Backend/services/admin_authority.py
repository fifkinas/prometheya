"""Who may edit whose card: the rank ladder, in one place.

Two questions, asked by every writer in the panel. Without them a foreman
could rewrite anybody's post, the director's included — and since a
specialization of 'shift_supervisor' is read as a management role elsewhere,
that was a direct route to self-promotion.

The top tier is exempt by owner decision: a plant with two directors had
nobody able to correct either of them.
"""

from fastapi import HTTPException

from core.role_registry import (
    FULL_AUTHORITY_RANK,
    role_rank,
)
from database.models import (
    Worker,
)

# The rank ladder, the listing order and the labels all moved into
# core/role_registry.py in batch 10, because they became rows a director edits
# rather than dictionaries a deploy edits. Read them through the registry —
# role_rank(), ordered_roles() — so a bundle created this morning is on the
# ladder too. FULL_AUTHORITY_RANK is what it always was: directors and above
# manage peers as well as subordinates and may hand out any role up to their
# own, while below that line the strictly-below rule still stands, which is
# what stops one foreman from rewriting another's post and walking himself up.


def has_full_authority(actor: Worker) -> bool:
    return role_rank(actor.system_role) >= FULL_AUTHORITY_RANK


def assert_can_manage(actor: Worker, target: Worker) -> None:
    """
    Forbids editing superiors, and peers for everyone below the top tier.

    Without this check a foreman (sub_admin) could rewrite anyone's specialization,
    including the director's. And since specialization == 'shift_supervisor' is
    treated as a management role, that was a direct route to self-promotion.

    The top tier is exempt by owner decision: a director could not touch another
    director at all — not the post, not the role, not deletion — so a plant with
    two directors had no one able to correct either of them. Full-authority
    actors therefore manage equals too; the guards against editing your OWN role
    and deleting yourself stay, and so does the first «Творець» (id=1).
    """
    if actor.id == target.id:
        return
    actor_rank = role_rank(actor.system_role)
    target_rank = role_rank(target.system_role)
    if actor_rank > target_rank or (has_full_authority(actor) and actor_rank == target_rank):
        return
    raise HTTPException(
        status_code=403,
        detail="Недостатньо прав: не можна редагувати профіль рівного або вищого за посадою",
    )
