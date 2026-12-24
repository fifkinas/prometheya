"""Who may edit whose card: the rank ladder, in one place.

Two questions, asked by every writer in the panel. Without them a foreman
could rewrite anybody's post, the director's included — and a post has handed
out a bundle since D1, so writing somebody's post is writing their rights.

The top tier is exempt by owner decision: a plant with two people at full
authority had nobody able to correct either of them. Since 07.10.2026
(«Х-3») the exemption has one exception: a «Програміст» card is a
programmer's to edit, and the bundle is a programmer's to grant.
"""

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.post_groups import NON_FLOOR_GROUPS, OFFICE_GROUP, group_label
from core.role_registry import (
    BUILTIN_ROLES,
    DEFAULT_ROLE_CODE,
    EXTERNAL_ONLY_PERMISSIONS,
    FULL_AUTHORITY_RANK,
    OFFICE_KEY_PERMISSIONS,
    SUPERVISOR_RANK,
    is_external_role,
    refresh_roles,
    role_rank,
    roles_snapshot,
)
from core.security import RequestReader, permissions_for
from core.spec_registry import refresh_specs, spec_facts
from core.timeutils import today_kyiv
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


# The one place a bundle could be handed out ABOVE the giver's own rank, keyed
# by who may do it. Empty since «Ж-13» (P-239, the owner's word of 18.12.2026
# replacing his decision of 27.08.2026): HR used to give «Програміст» upward,
# once and one way; now nobody does, and the programmer's bundle is a
# programmer's to grant like any other at the top. Two programmers stand on
# the plant, so nobody is stranded. The mapping stays as the shape of the rule
# so that a future exception is named here rather than computed, and
# `role_grant_refusal` still asks M2-19-1 of anything listed in it.
UPWARD_GRANTABLE_ROLES: dict[str, frozenset[str]] = {}


def has_full_authority(actor: Worker) -> bool:
    return role_rank(actor.system_role) >= FULL_AUTHORITY_RANK


def has_supervisor_authority(actor: Worker | RequestReader) -> bool:
    """Rank 5 and up: «Керівник зміни», «Директор», «Програміст».

    The doors that were rank 6 until 07.10.2026 («Х-2»): the owner's word is
    that the shift lead holds what the director holds, one rung lower. Every
    such door still runs the ladder in front of it (`assert_can_manage`,
    strictly lower), so the shift lead reaches everybody below rank 5 and
    neither the director nor the programmer.
    """
    return role_rank(actor.system_role) >= SUPERVISOR_RANK


# «Ж-11b» (P-239 D3, the owner's pick «C» of 18.12.2026 15:46): a date of
# «Оформлення» in the past. Below full authority a date may be set, or a run
# reach back, at most this many calendar days before today, the first fill
# included; further back is the director's or the programmer's. The shift lead
# is rank 5 and falls under it like HR. On the plant on 18.12 not one of the 32
# changes people made by hand in November and December was dated in the past,
# so the rule refuses nobody's ordinary work.
EMPLOYMENT_BACKDATE_DAYS = 7

# Nobody changes «Оформлення» or its date on their own card, full authority
# included: another manager does (acts 1, 2 and 3). A plant with one person at
# full authority sets that person's kind from a second top account.
OWN_EMPLOYMENT_REFUSAL = "Своє оформлення ніхто не змінює сам - це робить директор або програміст."


def employment_floor(actor: Worker) -> date | None:
    """The earliest day the actor may date «Оформлення» to, inclusive; None for full authority.

    Read from the server's clock (Kyiv), never the device's: the registration
    form and the card draw this day as their `min` (`/foreman/check-session`'s
    `guards.employment`, the card's `employment_earliest_since`).
    """
    if has_full_authority(actor):
        return None
    return today_kyiv() - timedelta(days=EMPLOYMENT_BACKDATE_DAYS)


def employment_backdate_refusal(
    actor: Worker,
    earliest_changed_day: date | None,
    *,
    run_started: date | None = None,
) -> str | None:
    """Why the actor may not change «Оформлення» from this day on, or None.

    `earliest_changed_day` is the first day whose kind the write changes: a
    typed date (registration, a change from a day, a date moved earlier), or
    the first day of the current run when a change reaches back into it (a
    date moved later where an earlier kind exists, a cancel). `run_started`
    names that run's start for the second case and picks its sentence; without
    it the day is a date somebody typed. A day of None (the write changes no
    day) is never refused. Every writer of the kind's history asks this before
    it writes (`tests/test_employment_backdate.py` reads the source for it).
    """
    floor = employment_floor(actor)
    if floor is None or earliest_changed_day is None or earliest_changed_day >= floor:
        return None
    if run_started is not None:
        return (
            f"Це оформлення діє з {run_started:%d.%m.%Y}, давніше ніж 7 днів тому, тому "
            "таку зміну робить директор або програміст. Напишіть їм, що саме виправити."
        )
    return (
        f"Дату оформлення раніше ніж {floor:%d.%m.%Y} ставить директор або програміст. "
        f"Ви можете поставити дату від {floor:%d.%m.%Y} до сьогодні; для давнішої "
        "напишіть їм, кого і з якого дня."
    )


def assert_employment_backdate(
    actor: Worker,
    earliest_changed_day: date | None,
    *,
    run_started: date | None = None,
) -> None:
    """`employment_backdate_refusal` as a 403, for the writers that raise."""
    refusal = employment_backdate_refusal(actor, earliest_changed_day, run_started=run_started)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)


def own_employment_refusal(actor: Worker, target_id: int) -> str | None:
    """Why the actor may not change «Оформлення» on this card: it is their own. None otherwise."""
    return OWN_EMPLOYMENT_REFUSAL if actor.id == target_id else None


def assert_not_own_employment(actor: Worker, target_id: int) -> None:
    """`own_employment_refusal` as a 403, asked by acts 1, 2 and 3 before they read the history."""
    refusal = own_employment_refusal(actor, target_id)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)


def employment_guard(actor: Worker, target_id: int) -> dict[str, str | None]:
    """What the card's «Оформлення» block tells this reader about the two rules above.

    `employment_earliest_since`: the floor as an ISO day, None for full
    authority; the date fields draw it as their `min`. `employment_locked_reason`:
    the own-card sentence on the reader's own card, else None; the controls
    are disabled with it beside them. Rides the office's block on the roster
    row, the save's answer and the cancel's answer.
    """
    floor = employment_floor(actor)
    return {
        "employment_earliest_since": floor.isoformat() if floor else None,
        "employment_locked_reason": own_employment_refusal(actor, target_id),
    }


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


def grantable_rights(actor: Worker) -> set[Permission]:
    """What the actor may tick onto a bundle or a person: the rights he holds.

    «ЗВ-4» adds the one written exception: an external-only right is held by
    no plant bundle, so «grant only what you hold» would leave nobody able to
    give it -- the holder of the key to the partner's post
    (`assign_external_posts`) gives it, onto the partner's bundle alone
    (`role_service.assert_external_only`). The rights editors read this set as
    `viewer_permissions`, so the row is live for him and grey for everybody else.

    «Ж-16b» adds the second, and it works both ways: a right of
    `OFFICE_KEY_PERMISSIONS` is given by the holder of the key to the posts
    with rights (`assign_office_posts`), whether or not he holds it, and never
    by a person who holds only the right.
    """
    held = set(permissions_for(actor))
    if holds_external_key(actor):
        held |= set(EXTERNAL_ONLY_PERMISSIONS)
    if holds_office_key(actor):
        held |= set(OFFICE_KEY_PERMISSIONS)
    else:
        held -= set(OFFICE_KEY_PERMISSIONS)
    return held


def ungrantable_sentence(missing: Iterable[Permission]) -> str:
    """Why these rights are not the actor's to give, in the words a person reads.

    A right given with the office key is named first and by who gives it: its
    holder reads «немає у вас» as a lie, and the way out is a colleague. The
    two named hold every door the key is asked at; the group leader and the
    shift lead of the post hold the key without the personal tick.
    """
    refused = list(missing)
    keyed = [p for p in refused if p in OFFICE_KEY_PERMISSIONS]
    if keyed:
        names = ", ".join(f"«{PERMISSION_LABELS.get(p, p.value)}»" for p in keyed)
        return f"Право {names} видає директор або програміст"
    names = ", ".join(PERMISSION_LABELS.get(p, p.value) for p in refused)
    return f"Не можна видати право, якого немає у вас: {names}"


def external_refusal(actor: Worker, *codes: str | None) -> str | None:
    """The sentence when one of these bundles is a partner's and the actor
    lacks the key -- None otherwise, including for every staff bundle."""
    if not any(is_external_role(code) for code in codes):
        return None
    if holds_external_key(actor):
        return None
    return EXTERNAL_POST_REFUSAL


# The posts of "Інше" («БХ-1», the owner, 07.11.2026: only the shift lead and
# the group leader, besides the director and the programmer, appoint the HR
# manager, the accountant and whoever forms the orders). The HR manager
# registers everybody and must not mint the accountant who pays her, so these
# posts are given by a key and not by REGISTER_WORKERS:
# "Призначає офісні посади", held by "Керівник зміни", "Директор",
# "Програміст" and the post
# bundle of «Груп лідер».
#
# The key is asked at the four doors the external key is asked at --
# registration (`admin_posts.assert_registrable_bundle`), the card's post
# change (`admin_people.update_worker_profile`), the grant of the bundle
# (`role_grant_refusal`, onto it and off it) and the bundle's own rights
# (`role_service.update_role`) -- and it is **outside the rank ladder for these
# posts, up to the holder's own rank**: the rank-4 group leader gives the
# rank-4 «Бухгалтер» and «HR-Менеджер», which the strictly-below rule would
# refuse him, and the ladder opens the card of a person who wears one of them
# for the post alone, nothing else on it (`may_change_office_post`). Moving
# that person off «Інше» onto any other post is additionally the wide door's,
# REGISTER_WORKERS, asked in `update_worker_profile`: the key alone moves a
# person only between office posts, or it would launder any post below its
# holder's rank through an office one. Never above his own rank: a director
# who raises «HR-менеджер» to rank 6 from «Права посади» has not thereby handed
# every group leader rank 6. Everything else about the target is as before --
# the ladder on every other act on that card (`can_manage` does not know the
# key), the programmer's and the partner's refusals, stealth, and M2-19-1: an
# equal grant lands only on somebody who can already sign in as themselves
# (`role_grant_refusal`), so at registration the key lifts nothing at the
# registrar's own rank (`admin_posts.assert_registrable_bundle`).
#
# Which bundles are «office» is read from the post dictionary cache
# (`core.spec_registry`), the same snapshot `foreman_service.reach_of` reads:
# a bundle is office when an office post points at it and no other post does,
# the outside partner's excluded (his key is ASSIGN_EXTERNAL_POSTS) and
# «Працівник» never -- a post typed in by raw SQL that points at the floor must
# not put a key on the floor. An empty cache knows no office bundle, which
# widens nothing; the doors that refuse refresh it first
# (`ensure_specs_fresh`).
OFFICE_POST_REFUSAL = (
    "Посади групи «Інше» призначає керівник зміни, груп-лідер, директор або програміст"
)
# Beside a greyed office post in the two grouped pickers, for a reader without
# the key -- the short form of the sentence above.
OFFICE_PICKER_NOTE = "призначає керівник зміни або груп-лідер"


def holds_office_key(actor: Worker) -> bool:
    return Permission.ASSIGN_OFFICE_POSTS in permissions_for(actor)


def is_office_post(code: str | None) -> bool:
    """Whether this post is one of «Інше» the key assigns (the partner's is not)."""
    fact = spec_facts().get(code or "")
    if fact is None or fact.group_code != OFFICE_GROUP:
        return False
    return not is_external_role(fact.default_role_code)


def office_role_codes() -> frozenset[str]:
    """The bundles of the office posts, as the dictionary snapshot has them."""
    office: set[str] = set()
    elsewhere: set[str] = set()
    for code, fact in spec_facts().items():
        (office if is_office_post(code) else elsewhere).add(fact.default_role_code)
    return frozenset(office - elsewhere - {DEFAULT_ROLE_CODE})


def office_refusal(actor: Worker, *codes: str | None) -> str | None:
    """The sentence when one of these bundles is an office post's and the actor
    lacks the key -- None otherwise, including for every other bundle."""
    office = office_role_codes()
    if not any(code in office for code in codes if code):
        return None
    if holds_office_key(actor):
        return None
    return OFFICE_POST_REFUSAL


def office_reach(actor: Worker, code: str | None) -> bool:
    """Whether the key lifts the ladder for this bundle: an office bundle, the
    key held, and no higher than the actor's own rank."""
    return (
        code is not None
        and code in office_role_codes()
        and holds_office_key(actor)
        and role_rank(code) <= role_rank(actor.system_role)
    )


def may_change_office_post(actor: Worker, target: Worker) -> bool:
    """«БХ-1»: the one act the office key opens on a card the ladder keeps shut.

    The target wears an office post's bundle within the key's reach
    (`office_reach`), so the ladder opens the card for that post and nothing
    else: not the password, the archive, the rights, the devices or any other
    field. The caller asks it only for a request that changes the post alone;
    the new bundle still goes through `role_grant_refusal`. A move off «Інше»
    onto a non-office post is additionally the wide door's (REGISTER_WORKERS),
    asked in `update_worker_profile`, so a key-only holder moves the person
    between office posts only.
    """
    return office_reach(actor, target.system_role)


def assert_may_change_post(actor: Worker, target: Worker, *, post_only: bool) -> None:
    """`assert_can_manage`, widened only for a post-alone change of a person
    wearing an office post within the actor's key (`may_change_office_post`).
    Every other refusal reads exactly as `assert_can_manage` words it."""
    if post_only and not can_manage(actor, target) and may_change_office_post(actor, target):
        return
    assert_can_manage(actor, target)


# «Ж-13» (P-239, the owner, 18.12.2026): who may give which post.
#
# A post is PLAIN when its group is neither «Керівництво» nor «Інше» and its
# bundle is the plain worker's: rank 0, not management, not external, no long
# session, no panel sections, and no right outside the shipped «Працівник» set
# (BUILTIN_ROLES, not the live row: a director who widens «Працівник» has not
# thereby widened what counts as plain). Computed at the moment of the write
# and never stored, so the day somebody ticks a right onto a floor post's
# bundle, that post stops being plain by itself.
#
# A plain change -- registering onto a plain post, moving a person from one
# plain post to another -- needs what it always needed: REGISTER_WORKERS (or
# a foreman's trade line) and the ladder over the person, asked by each door.
# It is plain only when the person's post AND bundle before it and after it
# are plain, so a welder who wears «Старший» by a separate role is not moved
# by HR, and a registration whose bundle is not the post's own plain one is
# not hers. Anything else needs the key `assign_office_posts`
# («Призначає посади з правами»), held by the shift lead, the group leader,
# the director and the programmer, and the ladder (`role_grant_refusal`, with «БХ-1»'s
# reach for the office posts as before).
#
# `post_grant_refusal` is the one function every writer of a person's post or
# bundle asks: the registration (`admin_people.create_worker_manually`), the
# card's post change and the trainee promotions (both through
# `admin_rights.apply_post_rights`), the post's base (`apply_post_base`) and
# the role route (`admin_roles.update_worker_role`).
# `tests/test_post_grant_doors.py` fails on a writer that does not.
PLAIN_POST_REFUSAL = (
    "Цю посаду призначає керівник зміни, груп-лідер, директор або програміст - "
    "вона дає права в системі. Ви призначаєте цехові посади."
)
# The same rule seen from the person's side: the post or the bundle they wear
# NOW is not plain, so moving them off it, even onto a plain post, is the key's.
PRESENT_POST_REFUSAL = (
    "Посаду цієї людини змінює керівник зміни, груп-лідер, директор або програміст - "
    "її теперішня посада дає права в системі. Ви призначаєте цехові посади."
)
# «Ж-15» D2 (19.12.2026): the same rule for the acts on a person that are not a
# post write. Below the key, archive, restore and a post change need a PLAIN
# PERSON (`is_plain_person`): a plain post, a plain bundle and no right granted
# to them alone. Said for the archive and the restore of anyone who is not
# plain, and for a post change of a person whose post and bundle are plain but
# who holds a granted right (a move would wipe it without a word). D5 adds the
# card merge (either card) and the removal of an empty card, the archive by
# other doors, so the sentence names them too.
PLAIN_PERSON_REFUSAL = (
    "Цю людину архівує, повертає з архіву, переводить на іншу посаду, об'єднує з дублем "
    "і видаляє її порожню картку керівник зміни, груп-лідер, директор або програміст - у неї "
    "є права в системі, від посади або надані окремо. Ви робите це для людей на цехових "
    "посадах без окремих прав."
)
# Beside the person's present post in a picker, for a reader without the key
# who cannot move them off it (rule 5): «{посада} (змінює ...)».
PRESENT_POST_NOTE = "змінює керівник зміни, груп-лідер, директор або програміст"
# Rule 9: the dictionary cannot open what the rule closed.
POST_GROUP_KEY_REFUSAL = (
    "Посади керівництва та групи «Інше» створює і переносить той, хто призначає посади з правами."
)

# The shipped «Працівник» set, the ceiling of a plain bundle.
PLAIN_RIGHTS: frozenset[Permission] = frozenset(BUILTIN_ROLES[DEFAULT_ROLE_CODE].permissions)


def is_plain_bundle(code: str | None) -> bool:
    """Whether a bundle is the plain worker's. Fails closed: a code the
    snapshot cannot name is not plain (no fallback to «Працівник» here)."""
    role = roles_snapshot().get(code or "")
    if role is None:
        return False
    return (
        role.rank == 0
        and not role.is_management
        and not role.is_external
        and not role.long_session
        and not role.control_panel_sections
        and set(role.permissions) <= PLAIN_RIGHTS
    )


def is_plain_post(code: str | None) -> bool:
    """Whether a post is plain. No post at all is plain (a postless person is a
    worker); a post the dictionary snapshot cannot name is not."""
    if code is None:
        return True
    fact = spec_facts().get(code)
    if fact is None:
        return False
    if fact.group_code in NON_FLOOR_GROUPS:
        return False
    return is_plain_bundle(fact.default_role_code)


def holds_granted_rights(worker: Worker) -> bool:
    """Whether a right was given to this person alone («окремо від посади»).

    `Worker.granted_permissions` is where such a grant lives, and the «Права»
    tab draws exactly that array: its known codes as `granted`, the codes this
    release no longer names as `unknown.granted` (`admin_rights._known` and
    `_unknown`). The two lists are empty together exactly when the array is,
    so the array is read here directly (admin_rights imports this module).
    A retired code counts: the tab names it and a post change would wipe it.
    """
    return bool(worker.granted_permissions)


def is_plain_person(worker: Worker) -> bool:
    """«Ж-15» D2: a plain post, a plain bundle and no right granted to them alone.

    The one test below the office key for the acts on a person: archive and
    restore (`admin_archive`) and a post change (`post_grant_refusal`'s
    «before»). Call `refresh_post_facts` first, on a row re-read inside the
    transaction.
    """
    return (
        is_plain_post(worker.specialization)
        and is_plain_bundle(worker.system_role)
        and not holds_granted_rights(worker)
    )


def plain_person_refusal(actor: Worker, worker: Worker) -> str | None:
    """Why an actor below the office key may not archive, restore, merge or remove this person.

    None when they may.

    A key holder (the shift lead, the group leader, the director, the
    programmer) is never refused here; the ladder and the management
    refusal of each door stay where they are.
    """
    if holds_office_key(actor) or is_plain_person(worker):
        return None
    return PLAIN_PERSON_REFUSAL


# Rule 10 («Ж-14», P-239): «Права посади» says on every post who may give it,
# from the same test `post_grant_refusal` asks, so the line and the door
# cannot disagree.
APPOINTED_BY_HR = "Призначає кадровик"
APPOINTED_BY_LEADERS = "Призначають лише керівники: посада дає права {rights}"
APPOINTED_BY_LEADERS_FOR = "Призначають лише керівники: {reasons}"


def who_gives_post(code: str) -> dict[str, Any]:
    """Who may give this post, in the words «Права посади» prints (rule 10).

    `plain` is `is_plain_post`'s verdict, the very test the doors ask. When it
    is not plain, the sentence lists the rights the bundle holds above the
    plain worker's set; a post that is not plain for another reason -- its
    group, its level, a management or a password bundle, panel sections --
    names that reason instead, so the line never ends on an empty list. Call
    `refresh_post_facts` first.
    """
    if is_plain_post(code):
        return {"plain": True, "text": APPOINTED_BY_HR}
    fact = spec_facts().get(code)
    role = roles_snapshot().get(fact.default_role_code) if fact is not None else None
    if fact is None or role is None:
        return {
            "plain": False,
            "text": APPOINTED_BY_LEADERS_FOR.format(reasons="набір прав посади не знайдено"),
        }
    beyond = ordered_permissions(set(role.permissions) - PLAIN_RIGHTS)
    if beyond:
        rights = ", ".join(f"«{PERMISSION_LABELS[right]}»" for right in beyond)
        return {"plain": False, "text": APPOINTED_BY_LEADERS.format(rights=rights)}
    reasons: list[str] = []
    if fact.group_code in NON_FLOOR_GROUPS:
        reasons.append(f"посада в групі «{group_label(fact.group_code)}»")
    if role.rank > 0:
        reasons.append(f"рівень посади {role.rank}")
    if role.is_management:
        reasons.append("керівна посада")
    if role.long_session:
        reasons.append("вхід із паролем і Telegram")
    if role.is_external:
        reasons.append("посада партнера")
    if role.control_panel_sections:
        reasons.append("розділи панелі керування")
    return {
        "plain": False,
        "text": APPOINTED_BY_LEADERS_FOR.format(reasons=", ".join(reasons) or "набір прав посади"),
    }


def post_bundle(code: str | None) -> str:
    """The post's own bundle as the snapshot has it, «Працівник» for no post."""
    if code is None:
        return DEFAULT_ROLE_CODE
    fact = spec_facts().get(code)
    return fact.default_role_code if fact is not None else ""


async def refresh_post_facts(db: AsyncSession) -> None:
    """Read the bundles and the posts afresh before a door decides: the rule is
    computed at the moment of the write, not from a minute-old snapshot."""
    await refresh_roles(db)
    await refresh_specs(db)


def post_grant_refusal(
    actor: Worker | None,
    target: Worker | None,
    *,
    new_post: str | None,
    new_role: str,
) -> str | None:
    """Why the actor may not put this post and this bundle on this person, or None.

    `target is None` is a registration: there is no «before», and the bundle
    has to be the post's own. `actor is None` is the system itself, which
    holds no key, so it makes plain changes only. Call `refresh_post_facts`
    first.

    A plain change returns None here and leaves REGISTER_WORKERS and the
    ladder over the person to the door, as before. A change that is not plain
    needs the key, then the ladder for the bundle (`role_grant_refusal`); at
    registration that ladder is `admin_posts.assert_registrable_bundle`'s, which
    the registration asks right after.
    """
    after = is_plain_post(new_post) and is_plain_bundle(new_role)
    granted = False
    if target is None:
        after = after and new_role == post_bundle(new_post)
        before = True
    else:
        before = is_plain_post(target.specialization) and is_plain_bundle(target.system_role)
        # «Ж-15» D2: «before» is the plain PERSON, so a right a key holder
        # granted to them alone is not wiped by a move below the key.
        granted = holds_granted_rights(target)
    if after and before and not granted:
        return None
    if actor is None or not holds_office_key(actor):
        if not after:
            return PLAIN_POST_REFUSAL
        return PRESENT_POST_REFUSAL if not before else PLAIN_PERSON_REFUSAL
    if target is None:
        return None
    return role_grant_refusal(actor, target, new_role)


def assert_post_grant(
    actor: Worker | None,
    target: Worker | None,
    *,
    new_post: str | None,
    new_role: str,
) -> None:
    """`post_grant_refusal` as a 403, for the doors that raise."""
    refusal = post_grant_refusal(actor, target, new_post=new_post, new_role=new_role)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)


def assignable_post(actor: Worker, code: str) -> bool:
    """What a picker may offer this reader (rule 5): a plain post to anybody
    who registers, every post to a holder of the key, who keeps today's greyed
    rows with their reasons (ladder, partner, office)."""
    return holds_office_key(actor) or is_plain_post(code)


def post_group_refusal(actor: Worker, *groups: str | None) -> str | None:
    """Rule 9: creating a post in «Керівництво» or «Інше», or moving one into or
    out of them, needs the key as well as MANAGE_POSTS."""
    if not any(group in NON_FLOOR_GROUPS for group in groups if group):
        return None
    if holds_office_key(actor):
        return None
    return POST_GROUP_KEY_REFUSAL


# M2-19-1's first sentence, also the answer to registering somebody straight
# onto an office post at the registrar's own rank.
SIGN_IN_FIRST_REFUSAL = (
    "Спершу людина має увійти й придумати собі пароль - лише тоді їй можна дати цю роль"
)


def sign_in_refusal(target: Worker) -> str | None:
    """M2-19-1: why a grant that does not go strictly downward may not land on
    this person -- they cannot yet sign in as themselves -- or None."""
    if not (target.password_hash or target.pin_code):
        return SIGN_IN_FIRST_REFUSAL
    if not target.tg_chat_id:
        return "Спершу людина має прив'язати Telegram - лише тоді їй можна дати цю роль"
    return None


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
        "Власну роль можна змінити лише на рівну за рівнем - "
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
    not care who the person is. The map is empty since 18.12.2026 («Ж-13»):
    the branch stays so a named pair, if the owner ever names one, keeps its
    sign-in precondition.

    Who may give a post that is not plain at all is asked before this, by
    `post_grant_refusal`; this function is the ladder for a holder of the key.

    The partner's post is asked first, both ways: onto him, and off him.
    """
    refusal = external_refusal(actor, new_role, target.system_role)
    if refusal:
        return refusal
    # «БХ-1»: an office post's bundle, onto the person and off them.
    refusal = office_refusal(actor, new_role, target.system_role)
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
        return sign_in_refusal(target)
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
        # «БХ-1»: the key lifts the strictly-below rule for an office post, up
        # to the holder's own rank -- and an equal grant is M2-19-1's case: it
        # lands only on somebody who can already sign in as themselves.
        if office_reach(actor, new_role):
            return sign_in_refusal(target)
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


def may_read_contacts(reader: Worker, person: Worker) -> bool:
    """«Ж-15» D1: whether `reader` may read `person`'s phone and e-mail.

    The gate of `GET /admin/worker/{id}/contacts` as one question: the route's
    REGISTER_WORKERS and the ladder its service asks (`can_manage`, one's own
    card included). `admin_people.get_worker_contacts` asks it, and so does
    the journal before it shows a contact value
    (`worker_journal.JournalSubjects`), so the two cannot drift apart.
    """
    return Permission.REGISTER_WORKERS in permissions_for(reader) and can_manage(reader, person)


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
