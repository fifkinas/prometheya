"""Who may edit whose card: the rank ladder, in one place.

Two questions, asked by every writer in the panel. Without them a foreman
could rewrite anybody's post, the director's included — and a post has handed
out a bundle since D1, so writing somebody's post is writing their rights.

The top tier is exempt by owner decision: a plant with two people at full
authority had nobody able to correct either of them. Since 07.10.2026
(«Х-3») the exemption has one exception: a «Програміст» card is a
programmer's to edit, and the bundle is a programmer's to grant.
"""

from fastapi import HTTPException

from core.permissions import Permission
from core.role_registry import (
    FULL_AUTHORITY_RANK,
    SUPERVISOR_RANK,
    is_external_role,
    role_rank,
)
from core.security import permissions_for
from database.models import (
    Worker,
)

# The rank ladder, the listing order and the labels all moved into
# core/role_registry.py in batch 10, because they became rows a director edits
# rather than dictionaries a deploy edits. Read them through the registry —
# role_rank(), ordered_roles() — so a bundle created this morning is on the
# ladder too. FULL_AUTHORITY_RANK is what it always was: «Директор» and above
# manage peers as well as subordinates and may hand out any role up to their
# own, while below that line the strictly-below rule still stands, which is
# what stops one foreman from rewriting another's post and walking himself up.
# SUPERVISOR_RANK («Х-2», 07.10.2026) opens the doors that were rank 6 —
# password resets, view-as, archiving management — to «Керівник зміни» as
# well, always behind the strictly-below rule, so he reaches everybody under
# rank 5 and never the director or the programmer.


# The one place a bundle may be handed out ABOVE the giver's own rank, keyed by
# who may do it.
#
# «Програміст» is whoever keeps this system running, and the owner's decision
# of 27.08.2026 is that HR onboards them the way she onboards anybody: makes
# the card, gives it the bundle, without the owner having to be at a computer.
#
# Handing out authority you do not hold is normally the definition of
# escalation, and this is one — an HR manager can put full authority on a card
# she just created. It is a decision rather than a hole because it only goes
# one way, and the carve-out is a single code rather than a rank comparison so
# that it stays that way:
#
# - once the bundle lands the target is rank 6, and `assert_can_manage` then
#   refuses her everything about them: the role back, the post, the card, the
#   deletion. She can give it and never take it.
# - she cannot aim it at herself. `self_role_change_refusal` refuses any change
#   to your own role below the top tier, and `assert_can_manage` runs before
#   this check, so the target has to be somebody she may already edit.
# - the grant is journalled under her name like every other role change, and
#   the victim's sessions are revoked by the same writer.
# - **and the appointee has to be somebody already, not a card she just made.**
#   The three arguments above are all about who holds the bundle afterwards,
#   and none of them noticed that the card can be empty. HR creates a person,
#   puts «Програміст» on them, and that account now has full authority, no
#   password and no Telegram — so the next thing to happen is that somebody
#   sets its first password and binds a chat to it, and the only person who
#   knows the phone number on that card is the person who typed it in. The
#   grant went one way; the authority came straight back. `role_grant_refusal`
#   therefore refuses an upward grant onto anybody who cannot already sign in
#   as themselves (04.09.2026 audit, M2-19-1).
UPWARD_GRANTABLE_ROLES: dict[str, frozenset[str]] = {"hr": frozenset({"programmer"})}


def has_full_authority(actor: Worker) -> bool:
    return role_rank(actor.system_role) >= FULL_AUTHORITY_RANK


def has_supervisor_authority(actor: Worker) -> bool:
    """Rank 5 and up: «Керівник зміни», «Директор», «Програміст».

    The doors that were rank 6 until 07.10.2026 («Х-2»): the owner's word is
    that the shift lead holds what the director holds, one rung lower. Every
    such door still runs the ladder in front of it (`assert_can_manage`,
    strictly lower), so the shift lead reaches everybody below rank 5 and
    neither the director nor the programmer.
    """
    return role_rank(actor.system_role) >= SUPERVISOR_RANK


# The bundle that stands above «Директор» on the same rank («Х-3», owner,
# 07.10.2026: «самая главная роль это программист, после программиста идет директор»). Rank 6 manages rank 6 -- two directors still correct each other
# -- except that a programmer's card is a programmer's to edit, and the bundle
# is a programmer's to grant.
PROGRAMMER_ROLE_CODE = "programmer"
PROGRAMMER_ONLY_REFUSAL = "Набір «Програміст» призначає і змінює лише програміст"


def wears_programmer(worker: Worker) -> bool:
    return worker.system_role == PROGRAMMER_ROLE_CODE


# The order partner's post («У-1», 02.10.2026). The owner:
# «посада, яку може призначати тільки програміст».
# Rank is the wrong word for it -- the partner
# manages nobody and sits at rank 0, below every foreman -- so the ladder alone
# would let anybody with REGISTER_WORKERS mint the post and any director re-post
# or re-tick it. One key instead, held by «Програміст» alone, asked at every
# door the ladder has: the grant (`role_grant_refusal`), the card
# (`can_manage` / `assert_can_manage`), the registration form
# (`admin_posts.assert_registrable_bundle`) and the bundle's own rights
# (`role_service.update_role`).
EXTERNAL_POST_REFUSAL = "Посаду зовнішнього партнера призначає і змінює лише програміст"


def holds_external_key(actor: Worker) -> bool:
    return Permission.ASSIGN_EXTERNAL_POSTS in permissions_for(actor)


def external_refusal(actor: Worker, *codes: str | None) -> str | None:
    """The sentence when one of these bundles is a partner's and the actor
    lacks the key -- None otherwise, including for every staff bundle."""
    if not any(is_external_role(code) for code in codes):
        return None
    if holds_external_key(actor):
        return None
    return EXTERNAL_POST_REFUSAL


def self_role_change_refusal(actor: Worker, target: Worker, new_role: str) -> str | None:
    """Why the actor may not move their OWN role there — None when they may.

    Sideways within your own rank, and nothing else: «Директор» and «Програміст»
    share rank 6, so that swap gains nothing and costs nothing, while downward
    would let the last full-authority holder strip the plant of anyone able to
    give the authority back.

    A predicate rather than a raise, because there are now two callers with two
    different jobs: `set_worker_role` enforces it, and the post-change prompt
    («Посада „X“ за замовчуванням дає „Y“ — застосувати?») uses it to decide
    whether offering the button would be honest. The enforcement is still only
    in the writer — this function decides nothing on its own.
    """
    if target.id != actor.id:
        return None
    if has_full_authority(actor) and role_rank(new_role) == role_rank(actor.system_role):
        return None
    return (
        "Власну роль можна змінити лише на рівну за рівнем — "
        "знизити чи підвищити її може лише інший керівник"
    )


def role_grant_refusal(actor: Worker, target: Worker, new_role: str) -> str | None:
    """Why the actor may not hand this bundle to THIS person — None when they may.

    The same ladder as `assert_can_manage`, asked about the ROLE rather than
    about the person: full authority may grant up to its own tier, everyone
    below may grant strictly beneath themselves. See the docstring above for
    why this returns a sentence instead of raising it.

    One exception, and it is named rather than computed — UPWARD_GRANTABLE_ROLES
    — and since 04.09.2026 the exception has a precondition, which is the only
    reason this function needs the target at all. The ladder itself still does
    not care who the person is.

    The partner's post is asked first, both ways: onto him, and off him.
    """
    refusal = external_refusal(actor, new_role, target.system_role)
    if refusal:
        return refusal
    if new_role in UPWARD_GRANTABLE_ROLES.get(actor.system_role or "", frozenset()):
        # The upward grant is for onboarding somebody who keeps the plant
        # running, not for animating a card. An account that holds no
        # credential and no chat cannot sign in as itself, so whoever knows the
        # phone number on it signs in as it instead — and that is the person
        # who typed the number in. Refused here rather than at the four
        # stamping sites, because this is the one branch where the giver ends
        # up outranked by the gift.
        #
        # Not scoped to `password_2fa_roles()`, deliberately. That would read
        # the registry, which falls back to BUILTIN_ROLES after a database
        # blip, and a fallback that answers «not a password bundle» would skip
        # this check on exactly the grant it exists for. The carve-out is a
        # named pair either way; every upward grant is to authority.
        if not (target.password_hash or target.pin_code):
            return (
                "Спершу людина має увійти й придумати собі пароль — лише тоді їй можна дати цю роль"
            )
        if not target.tg_chat_id:
            return "Спершу людина має прив'язати Telegram — лише тоді їй можна дати цю роль"
        return None
    actor_rank = role_rank(actor.system_role)
    if has_full_authority(actor):
        if role_rank(new_role) > actor_rank:
            return "Не можна призначити роль, вищу за вашу"
        # «Х-3»: rank 6 grants up to its own rank, but the programmer's own
        # bundle is the programmer's -- onto a card and off it. The second half
        # is `can_manage`'s rule seen from the role side: a director could
        # otherwise re-post a programmer onto «Директор» by the role door.
        if not wears_programmer(actor) and PROGRAMMER_ROLE_CODE in (new_role, target.system_role):
            return PROGRAMMER_ONLY_REFUSAL
        return None
    if role_rank(new_role) >= actor_rank:
        return "Не можна призначити роль, рівну вашій або вищу"
    return None


def can_manage(actor: Worker, target: Worker) -> bool:
    """The ladder as a question rather than a refusal.

    Same rule as `assert_can_manage` below, which is written in terms of this
    one so the two cannot drift. Read by lists that must not offer a card the
    save would answer with a 403 — «До заповнення» is the first of them.
    """
    if actor.id == target.id:
        return True
    if external_refusal(actor, target.system_role):
        return False
    actor_rank = role_rank(actor.system_role)
    target_rank = role_rank(target.system_role)
    if actor_rank > target_rank:
        return True
    if has_full_authority(actor) and actor_rank == target_rank:
        # «Х-3»: peers at the top correct each other, except that nobody but
        # a programmer edits a programmer.
        return wears_programmer(actor) or not wears_programmer(target)
    return False


def assert_can_manage(actor: Worker, target: Worker) -> None:
    """
    Forbids editing superiors, and peers for everyone below the top tier.

    Without this check a foreman (sub_admin) could rewrite anyone's specialization,
    including his own boss's. And a post hands out its own bundle since D1, so
    writing somebody's post is writing their rights — including his own.

    The top tier is exempt by owner decision: one «Директор» could not touch
    another at all — not the post, not the role, not deletion — so a plant with
    two of them had no one able to correct either. Full-authority
    actors therefore manage equals too; the guards against editing your OWN role
    and deleting yourself stay, and so does the first «Творець» (id=1).
    """
    if can_manage(actor, target):
        return
    programmer_refusal = (
        PROGRAMMER_ONLY_REFUSAL if has_full_authority(actor) and wears_programmer(target) else None
    )
    raise HTTPException(
        status_code=403,
        detail=external_refusal(actor, target.system_role)
        or programmer_refusal
        or "Недостатньо прав: не можна редагувати профіль рівного або вищого за посадою",
    )
