"""The post owns its bundle: who may edit it, and what a post move does.

Batch D1, the machinery half. The route-level behaviour of a post change
lives in test_post_role_suggestion.py; here are the pieces around it:

- a reset is a real revocation — the old cookie dies with the old rights;
- the nightly promotion pass (actor=None) resets without a ladder, because
  its choices were pre-filtered by `promotion_refusal`;
- «Без посади» is the «Працівник» base, as it always was;
- editing a post's base reaches the people wearing it (holder bump);
- the post bundles are machinery: the roles CRUD refuses them and the panel
  list never shows them.
"""

import pytest
from sqlalchemy import select

from core.errors import ForbiddenError
from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, refresh_roles
from database.models import AdminActionLog, Specialization
from services.admin_authority import PLAIN_PERSON_REFUSAL
from services.admin_people import create_worker_manually
from services.admin_rights import apply_post_rights, update_post_rights

pytestmark = pytest.mark.db


class _Draft:
    def __init__(self, rank=None, permissions=None, is_management=None, long_session=None):
        self.rank = rank
        self.permissions = permissions
        self.is_management = is_management
        self.long_session = long_session


async def _spec(db, code: str) -> Specialization:
    return (
        await db.execute(select(Specialization).where(Specialization.code == code))
    ).scalar_one()


async def test_a_reset_kills_the_cookie_minted_under_the_old_rights(
    db, client, make_worker, auth_cookie
):
    """The cookie's lifetime is fixed when it is minted, so a demoted foreman
    would otherwise carry a 30-day session into a rank-0 post. The version
    bump is what makes the reset true."""
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", specialization="solderer")
    old_cookie = auth_cookie(foreman)

    alive = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert alive.status_code == 200, alive.text

    res = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "welder", "is_hidden": False},
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"] is not None

    dead = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert dead.status_code == 401, "стара кука мала померти разом зі старими правами"


async def test_the_nightly_pass_resets_without_a_ladder(db, make_worker):
    """actor=None is the promotion job: nobody signed the request, and the
    choices were already filtered through `promotion_refusal`. The wipe and
    the journal still happen, «Система» is an honest author. It holds no key,
    so since «Ж-15» D2 it moves a plain person only: a revoked deviation is
    wiped, a right granted alone is refused with the row untouched."""
    worker = await make_worker(
        "worker",
        specialization="welder",
        revoked_permissions=[Permission.SUBMIT_REPORTS.value],
    )
    spec = await _spec(db, "welder")

    result = await apply_post_rights(
        db,
        worker,
        new_spec="welder",
        old_spec_label="Стажер зварник",
        new_spec_label="Зварник",
        actor=None,
    )

    assert result is not None
    assert result["new_role"] == spec.default_role_code
    assert result["removed_overrides"] == 1
    assert worker.revoked_permissions == []
    assert worker.system_role == spec.default_role_code

    lines = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
        .scalars()
        .all()
    )
    assert any(
        line.admin_name == "Система" and worker.full_name in line.description for line in lines
    )

    granted = await make_worker(
        "worker",
        specialization="welder",
        granted_permissions=[Permission.ACCESS_CONTROL_PANEL.value],
    )
    with pytest.raises(ForbiddenError) as refused:
        await apply_post_rights(
            db,
            granted,
            new_spec="welder",
            old_spec_label="Стажер зварник",
            new_spec_label="Зварник",
            actor=None,
        )
    assert str(refused.value.detail) == PLAIN_PERSON_REFUSAL
    assert granted.granted_permissions == [Permission.ACCESS_CONTROL_PANEL.value]


async def test_a_keepers_move_onto_a_password_post_opens_the_hour_for_a_plant_worker(
    db, make_worker
):
    """The third of the four events that leave somebody without a password.

    «Старший зварник» clones the `senior` bundle, which is long_session, so a
    solderer moved onto it acquires a password login and no password. From
    «Х-4» (08.10.2026) to «СК-54» the plant's road was the phone or the tablet
    by the door and the row carried no hour. Since «СК-54» (P-187.4) there is
    one road for everybody: a keeper's move opens the hour with a code, plant
    and partner alike.
    """
    # The suite runs on BUILTIN_ROLES on purpose (see `fresh_role_registry`),
    # and post bundles are not in it — so `_same_rights` would read two empty
    # records, call «Паяльщик» and «Старший зварник» the same rights, and take
    # the silent-repoint branch that exists for solderer→welder. Production
    # fills the registry in `lifespan`; this is the test standing where
    # production stands.
    await refresh_roles(db)
    boss = await make_worker("super_admin")
    person = await make_worker("worker", specialization="solderer")

    await apply_post_rights(
        db,
        person,
        new_spec="senior_welder",
        old_spec_label="Паяльщик",
        new_spec_label="Старший зварник",
        actor=boss,
    )

    assert person.first_password_open_until is not None


async def test_a_move_onto_the_partners_post_opens_the_hour(db, make_worker):
    """«Менеджер замовлень» is worn from Dnipro, where no plant tablet stands,
    so the hour stays the partner's way to a first password. The programmer is
    the actor because nobody else may move a person onto that post («У-1»)."""
    await refresh_roles(db)  # same reason as the test above
    programmer = await make_worker("programmer")
    person = await make_worker("worker", specialization="solderer", phone="+380501112244")

    await apply_post_rights(
        db,
        person,
        new_spec="order_manager",
        old_spec_label="Паяльщик",
        new_spec_label="Менеджер замовлень",
        actor=programmer,
    )

    assert person.first_password_open_until is not None


async def test_a_move_between_two_shop_floor_posts_opens_nothing(db, make_worker):
    """Neither post has a password door, so an hour on the row would be about
    a screen this person never reaches."""
    boss = await make_worker("super_admin")
    person = await make_worker(
        "worker",
        specialization="solderer",
        granted_permissions=[Permission.ACCESS_CONTROL_PANEL.value],
    )

    await apply_post_rights(
        db,
        person,
        new_spec="welder",
        old_spec_label="Паяльщик",
        new_spec_label="Зварник",
        actor=boss,
    )

    assert person.first_password_open_until is None


async def test_the_window_rides_the_callers_transaction_and_commits_nothing(
    db, make_worker, monkeypatch
):
    """The transactional pin, and the whole reason this function does not commit.

    The stamp is written early — beside the token bump — while
    `update_worker_profile` still has four guards to run after this returns
    (a payroll-number clash, `employed_since`, a contact clash, stealth). Each
    of them raises, and `get_db` rolls the session back, so a save the server
    refused takes the stamp down with the rest of the row.

    All of that holds only while the write here is uncommitted, so that is what
    is pinned. A refactor that gave this function a commit of its own would
    leave an hour standing open on the account of somebody whose card the
    director was told had NOT been saved — and no screen anywhere would say so.
    """
    # The partner's post, because since «Х-4» it is the only move that stamps
    # an hour at all — the rule is about any write here, and this is the one
    # that would leave a visible window behind.
    await refresh_roles(db)  # same reason as the test above
    programmer = await make_worker("programmer")
    person = await make_worker("worker", specialization="solderer", phone="+380501112255")

    commits: list[str] = []

    async def _refuse_to_commit() -> None:
        commits.append("commit")

    monkeypatch.setattr(db, "commit", _refuse_to_commit)

    await apply_post_rights(
        db,
        person,
        new_spec="order_manager",
        old_spec_label="Паяльщик",
        new_spec_label="Менеджер замовлень",
        actor=programmer,
    )

    assert commits == [], "apply_post_rights must leave the commit to its caller"
    assert person.first_password_open_until is not None


class _NewWorker:
    """What the router's payload looks like to `create_worker_manually`."""

    def __init__(self, full_name, specialization, phone=None):
        self.full_name = full_name
        self.specialization = specialization
        self.phone = phone
        self.email = None
        self.unique_code = None
        self.starts_on = None


async def test_a_card_opened_straight_onto_a_password_post_opens_no_hour(db, make_worker):
    """The fourth event, and the one easiest to forget: nobody was promoted
    here, the account was simply born with a password login and no password.

    `assert_registrable_bundle` already refuses such a post without a contact,
    which is why the phone is here — the password login is found by phone or
    e-mail, and an account with neither can never sign in at all. Since «Х-4»
    a plant card carries no hour: the person scans the tablet's QR by the
    entrance and sets the password there.
    """
    boss = await make_worker("super_admin")

    person = await create_worker_manually(
        db, _NewWorker("Старша Оксана", "senior_welder", phone="+380501112233"), boss
    )

    assert person.first_password_open_until is None


async def test_a_card_opened_onto_the_partners_post_opens_no_hour(db, make_worker):
    # «СК-54»: a new card opens nothing; the keeper opens the hour from the card
    # («Відкрити вікно для пароля») and reads the code then.
    await refresh_roles(db)  # the post bundle, as in the move tests above
    programmer = await make_worker("programmer")

    person = await create_worker_manually(
        db, _NewWorker("Партнер Дмитро", "order_manager", phone="+380501112266"), programmer
    )

    assert person.first_password_open_until is None


async def test_a_card_opened_onto_a_shop_floor_post_opens_nothing(db, make_worker):
    boss = await make_worker("super_admin")

    person = await create_worker_manually(db, _NewWorker("Паяльщик Петро", "solderer"), boss)

    assert person.first_password_open_until is None


async def test_no_post_means_the_worker_base(db, make_worker):
    """«Без посади» has always meant «Працівник» — the reset formula keeps it
    that way instead of leaving the old bundle behind."""
    boss = await make_worker("super_admin")
    senior = await make_worker("senior", specialization=None)

    result = await apply_post_rights(
        db,
        senior,
        new_spec=None,
        old_spec_label="Старший зварник",
        new_spec_label="Без посади",
        actor=boss,
    )

    assert result is not None
    assert result["new_role"] == "worker"
    assert senior.system_role == "worker"


async def test_narrowing_a_post_base_reaches_its_wearers(db, make_worker):
    """The bundle edit and the people wearing it are one change: a right the
    post lost at 16:00 must not keep working on the shop floor until every
    cookie expires on its own."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "packer")
    wearer = await make_worker(spec.default_role_code, specialization="packer")
    assert (wearer.token_version or 0) == 0

    result = await update_post_rights(
        db,
        spec.id,
        _Draft(permissions=[Permission.VIEW_OWN_LOGS.value]),
        boss,
    )

    assert result["changed"] is True
    await db.refresh(wearer)
    assert (wearer.token_version or 0) == 1, "звуження бази мало бампнути носіїв"


async def test_the_view_as_key_cannot_be_ticked_onto_a_post(db, make_worker):
    """«Права посади» goes through `update_role` too, so the rank-6 bound of
    «К-N15b» meets it there — a post's own bundle carries the post's rank."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")

    with pytest.raises(ForbiddenError) as e:
        await update_post_rights(
            db,
            spec.id,
            _Draft(permissions=[Permission.VIEW_AS_OTHER.value]),
            boss,
        )
    assert "ключ обслуговування" in e.value.detail


async def test_the_roles_crud_refuses_post_bundles(db, client, make_worker, auth_cookie):
    """One row edited from two screens is one change under two names in the
    journal — the post's bundle is edited from «Права посади» and nowhere
    else, and it lives and dies with the post."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")

    edited = await client.put(
        f"/api/v1/admin/roles/{spec.default_role_code}",
        json={"rank": 1},
        headers=auth_cookie(boss),
    )
    assert edited.status_code == 403, edited.text
    assert "Довіднику посад" in edited.json()["detail"]

    deleted = await client.delete(
        f"/api/v1/admin/roles/{spec.default_role_code}",
        headers=auth_cookie(boss),
    )
    assert deleted.status_code == 403, deleted.text


async def test_the_panel_list_never_shows_the_machinery(db, client, make_worker, auth_cookie):
    """«Системні ролі» is for bundles a person hands out. Nineteen auto-managed
    post rows would bury the seven that matter — and invite exactly the edits
    the CRUD above refuses."""
    boss = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    codes = {row["role"] for row in res.json()["data"]}
    assert "worker" in codes
    assert not any(code.startswith("post_") for code in codes), codes


async def test_a_fresh_post_clones_the_worker_permission_set(db, make_worker):
    """The clone is exact — permissions too, not only the flags. Guarded here
    because seed_post_bundle copies from the registry record, and a drift
    between BUILTIN_ROLES and the seeded rows would surface as a post that
    silently grants more or less than «Працівник»."""
    import uuid

    from services.admin_posts import create_specialization

    boss = await make_worker("super_admin")
    spec = await create_specialization(db, f"Посада {uuid.uuid4().hex[:6]}", boss)

    from database.models import RolePermission

    granted = set(
        (
            await db.execute(
                select(RolePermission.permission_code).where(
                    RolePermission.role_code == spec.default_role_code
                )
            )
        )
        .scalars()
        .all()
    )
    assert granted == {p.value for p in BUILTIN_ROLES["worker"].permissions}


async def test_a_seeded_post_gets_a_bundle_named_in_ukrainian(db, make_worker):
    """`roles.label_uk` is read out loud — it may not hold an English code.

    D1 filled it with `specializations.code` on the reasoning that a post's
    code IS its display string. That holds for the rows a director types in
    and not for the seeded ones, so seventeen bundles reached production
    labelled `solderer`, `handyman`, `trainee`, and the dossier's rights tab
    told the plant «База — за посадою: trainee» about one of its trainees.
    """
    from database.models import Role

    for code, expected in (
        ("welder", "Зварник"),
        ("solderer", "Паяльщик"),
        ("packer", "Пакувальник"),
    ):
        spec = await _spec(db, code)
        role = (
            await db.execute(select(Role).where(Role.code == spec.default_role_code))
        ).scalar_one()
        assert role.label_uk == expected, f"{code}: {role.label_uk}"


async def test_a_post_the_director_typed_in_is_its_own_label(db, make_worker):
    """The other half of the dictionary, and the reason the fix is a lookup
    with a fallback rather than a translation table that has to be complete:
    a post named from the panel has no entry and needs none."""
    from database.models import Role
    from services.admin_posts import create_specialization

    boss = await make_worker("super_admin")
    spec = await create_specialization(db, "Стажер пакувальник", boss)

    role = (await db.execute(select(Role).where(Role.code == spec.default_role_code))).scalar_one()
    assert role.label_uk == "Стажер пакувальник"


async def test_seeding_a_bundle_translates_the_code_it_is_named_for(db):
    """The line the migration above repairs after the fact.

    Every post a director creates today is typed in Ukrainian, so the two
    tests above cannot tell `post_label(spec.code)` from `spec.code` on the
    creation path — which is exactly how the bug got past its own batch. This
    drives `seed_post_bundle` with a seeded English code directly.
    """
    from core.role_registry import post_role_code
    from core.schemas import ROLE_TRANSLATIONS
    from database.models import Role
    from services.admin_rights import seed_post_bundle

    taken = set((await db.execute(select(Specialization.code))).scalars().all())
    code = next(c for c in ROLE_TRANSLATIONS if c not in taken)

    # The label the dictionary would hold for a seeded code since
    # f3b8d2c6a917 — `label_uk` is NOT NULL, and this row must be the one the
    # migration would have written, or the assertion below would be comparing
    # the bundle's name against a label nothing ever stored.
    spec = Specialization(code=code, label_uk=ROLE_TRANSLATIONS[code], display_order=71)
    db.add(spec)
    await db.flush()
    await seed_post_bundle(db, spec)
    await db.flush()

    role = (await db.execute(select(Role).where(Role.code == post_role_code(spec.id)))).scalar_one()
    assert role.label_uk == ROLE_TRANSLATIONS[code]
    assert role.label_uk != code


# --------------------------------------------------------------------------
# «Л-2d», fix 1 — the screen has a reader who is not a writer
# --------------------------------------------------------------------------


async def test_hr_may_read_what_a_post_she_names_actually_grants(
    db, client, make_worker, auth_cookie
):
    """Naming a post is HR's work; deciding what it may do is not.

    That split stands — the PUT below is still MANAGE_SYSTEM — but it used to
    be enforced by hiding the answer, so whoever named posts could not see
    what the one they were naming grants. «This post does nothing» and «this
    post opens the panel» is exactly what somebody needs before putting a
    person on it.
    """
    hr = await make_worker("hr")
    spec = await _spec(db, "solderer")

    res = await client.get(
        f"/api/v1/admin/specializations/{spec.id}/permissions", headers=auth_cookie(hr)
    )

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["role_code"] == spec.default_role_code
    assert Permission.PRINT_LABELS.value in data["permissions"]


async def test_a_reader_who_may_not_save_is_told_so_before_the_form(
    db, client, make_worker, auth_cookie
):
    """A read-only screen that looks editable is how somebody fills a form and
    meets a 403 at the end of it. The server says `editable`, the client greys
    the controls, and the sentence names who to ask."""
    hr = await make_worker("hr")
    spec = await _spec(db, "solderer")

    res = await client.get(
        f"/api/v1/admin/specializations/{spec.id}/permissions", headers=auth_cookie(hr)
    )

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["editable"] is False
    assert data["refusal"] == ("Права посади змінює «Директор». Ви бачите їх лише для перегляду.")


async def test_the_director_is_told_he_may_save(db, client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")

    res = await client.get(
        f"/api/v1/admin/specializations/{spec.id}/permissions", headers=auth_cookie(boss)
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["editable"] is True
    assert res.json()["data"]["refusal"] is None


async def test_the_read_still_needs_one_of_the_two_rights(db, client, make_worker, auth_cookie):
    """Dropping the read to MANAGE_POSTS is not opening it to the shop floor.

    The refusal names both rights because either one opens the screen:
    MANAGE_SYSTEM does not imply MANAGE_POSTS, so a bundle a director builds
    could otherwise hold the key to the save and not to the screen.
    """
    foreman = await make_worker("sub_admin")
    spec = await _spec(db, "solderer")

    res = await client.get(
        f"/api/v1/admin/specializations/{spec.id}/permissions", headers=auth_cookie(foreman)
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == (
        "Права посади бачить той, хто має право «Керує довідником посад» або «Керує системою»."
    )


async def test_reading_the_rights_is_not_permission_to_change_them(
    db, client, make_worker, auth_cookie
):
    """The whole point of the split: HR opens the screen and the save is still
    the director's. Asserted through the route rather than the service, because
    it is the route's dependency that was changed."""
    hr = await make_worker("hr")
    spec = await _spec(db, "solderer")

    res = await client.put(
        f"/api/v1/admin/specializations/{spec.id}/permissions",
        json={"rank": 3},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 403, res.text
