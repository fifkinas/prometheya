"""The dossier's «Права» tab: one person, one checkbox, one journal line.

Batch D1. The person carries two arrays of deviations from their post's base
(`granted_permissions` / `revoked_permissions`); `set_worker_permission` is
the only writer and flips exactly one cell. The semantics under test:

- the arrays store DEVIATIONS, not state — re-ticking a base right clears the
  revocation instead of writing a redundant grant;
- you may hand out only what you hold, never your own rights, and only down
  the ladder;
- the break-glass pair on a «Директор» wearer is not strippable by anybody;
- taking a right away ends the person's sessions; handing one out does not.
"""

from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from core.errors import ForbiddenError
from core.permissions import Permission
from core.security import permissions_for
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Worker, WorkerJournalEntry, WorkerSession
from services.admin_rights import set_worker_permission, worker_rights_payload

pytestmark = pytest.mark.db

PANEL = Permission.ACCESS_CONTROL_PANEL.value


async def _journal(db, action_type: str = "Доступ") -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description).where(AdminActionLog.action_type == action_type)
    )
    return list(rows.scalars().all())


def _session(worker: Worker, jti: str) -> WorkerSession:
    return WorkerSession(
        worker_id=worker.id,
        jti=jti,
        device_label="Телефон",
        expires_at=now_kyiv() + timedelta(days=1),
    )


async def test_a_grant_lands_in_the_array_and_ends_no_sessions(db, make_worker):
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")
    db.add(_session(worker, "grant-keeps-this-one"))
    await db.flush()

    result = await set_worker_permission(db, worker.id, PANEL, True, director)

    assert result["changed"] is True
    assert result["sessions_ended"] == 0, "чиста видача не має нікого розлогінювати"
    assert PANEL in result["granted"]
    assert Permission.ACCESS_CONTROL_PANEL in permissions_for(worker)
    assert (worker.token_version or 0) == 0


async def test_a_revocation_of_a_base_right_ends_the_sessions(db, make_worker):
    """A right taken away at 16:00 that keeps working until the cookie expires
    is not taken away — the shrink bumps token_version and stamps every live
    device revoked."""
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")
    db.add(_session(worker, "revoke-ends-this-one"))
    await db.flush()

    result = await set_worker_permission(
        db, worker.id, Permission.PRINT_LABELS.value, False, director
    )

    assert result["changed"] is True
    assert result["sessions_ended"] == 1
    assert Permission.PRINT_LABELS.value in result["revoked"]
    assert Permission.PRINT_LABELS not in permissions_for(worker)
    assert worker.token_version == 1


async def test_re_ticking_a_base_right_clears_the_revocation_not_adds_a_grant(db, make_worker):
    """Back to the base state means EMPTY arrays: a `granted` row the bundle
    already covers would badge the person «змінено вручну» over nothing."""
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker", revoked_permissions=[Permission.PRINT_LABELS.value])

    result = await set_worker_permission(
        db, worker.id, Permission.PRINT_LABELS.value, True, director
    )

    assert result["changed"] is True
    assert result["granted"] == []
    assert result["revoked"] == []
    assert Permission.PRINT_LABELS in permissions_for(worker)


async def test_ticking_what_the_base_already_grants_is_a_no_op(db, make_worker):
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")

    result = await set_worker_permission(
        db, worker.id, Permission.PRINT_LABELS.value, True, director
    )

    assert result == {"changed": False, "sessions_ended": 0}
    assert await _journal(db) == [], "холостий клік не має лишати запису"


async def test_own_rights_are_refused_whoever_asks(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(ForbiddenError) as e:
        await set_worker_permission(db, director.id, PANEL, True, director)
    assert "лише інший керівник" in e.value.detail


async def test_the_ladder_holds_between_equals(db, make_worker):
    """Two HR managers must not rewrite each other's rights — the same
    equal-rank rule as everywhere else on the ladder."""
    one = await make_worker(role="hr")
    other = await make_worker(role="hr")

    with pytest.raises(HTTPException) as e:
        await set_worker_permission(db, other.id, PANEL, True, one)
    assert e.value.status_code == 403


async def test_nobody_grants_a_right_they_do_not_hold(db, make_worker):
    hr = await make_worker(role="hr")
    worker = await make_worker(role="worker")

    with pytest.raises(ForbiddenError) as e:
        await set_worker_permission(db, worker.id, Permission.MANAGE_SYSTEM.value, True, hr)
    assert "немає у вас" in e.value.detail


async def test_the_view_as_key_is_refused_to_anybody_below_the_top_tier(db, make_worker):
    """«К-N15b», owner 12.09.2026: the key is bounded to rank 6 on a person
    exactly as it is on a bundle, or one tick here would walk around that."""
    director = await make_worker(role="super_admin")
    hr = await make_worker(role="hr")

    with pytest.raises(ForbiddenError) as e:
        await set_worker_permission(db, hr.id, Permission.VIEW_AS_OTHER.value, True, director)
    assert "ключ обслуговування" in e.value.detail

    await db.refresh(hr)
    assert Permission.VIEW_AS_OTHER.value not in (hr.granted_permissions or [])


async def test_the_view_as_key_may_still_be_taken_off_a_top_tier_holder(db, make_worker):
    """Only the grant is bounded. The asymmetry is the point: a director takes
    the key off somebody without first having to move them up the ladder.

    The holder is «Керівник зміни»: rank 5 carries the key since d4a8f2c6e917
    («Х-1»), and the programmer is no longer the director's to edit («Х-3»)."""
    director = await make_worker(role="super_admin")
    shift_lead = await make_worker(role="shift_lead")

    result = await set_worker_permission(
        db, shift_lead.id, Permission.VIEW_AS_OTHER.value, False, director
    )

    assert result["changed"] is True
    assert Permission.VIEW_AS_OTHER not in permissions_for(shift_lead)


async def test_the_break_glass_pair_is_not_strippable(db, make_worker):
    """The wearer of «Директор» keeps ACCESS_CONTROL_PANEL and MANAGE_SYSTEM
    whoever asks: an emergency account that cannot reach «Системні ролі»
    cannot put any of this back."""
    programmer = await make_worker(role="programmer")
    owner = await make_worker(role="super_admin")

    with pytest.raises(ForbiddenError) as e:
        await set_worker_permission(db, owner.id, Permission.MANAGE_SYSTEM.value, False, programmer)
    assert "незнімне" in e.value.detail


async def test_the_journal_names_the_right_and_the_person(db, make_worker):
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")

    await set_worker_permission(db, worker.id, PANEL, True, director)

    lines = await _journal(db)
    assert any(
        worker.full_name in line and "окремо від посади" in line and "Надано право" in line
        for line in lines
    ), lines


async def test_a_garbage_code_is_a_422_at_the_route(client, db, make_worker, auth_cookie):
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")

    resp = await client.put(
        f"/api/v1/admin/worker/{worker.id}/permissions",
        json={"permission": "fly_to_the_moon", "enabled": True},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 422
    assert "Невідоме право" in resp.json()["detail"]


async def test_the_payload_greys_out_what_the_viewer_may_not_touch(db, make_worker):
    """`editable`/`refusal` are data so the panel disables a checkbox instead
    of letting the save come back 403 — the same person reading their own tab
    is the first such case."""
    hr = await make_worker(role="hr")

    own = await worker_rights_payload(db, hr.id, hr)
    assert own["editable"] is False
    assert "лише інший керівник" in own["refusal"]
    # The password tools are drawn from this payload's own flag: post bundles
    # are filtered out of GET /admin/roles, so the panel cannot look it up.
    assert own["long_session"] is True

    peer = await make_worker(role="hr")
    peers = await worker_rights_payload(db, peer.id, hr)
    assert peers["editable"] is False

    worker = await make_worker(role="worker", granted_permissions=[PANEL])
    theirs = await worker_rights_payload(db, worker.id, hr)
    assert theirs["editable"] is True
    assert theirs["long_session"] is False
    assert PANEL in theirs["granted"]
    assert PANEL in theirs["effective"]


async def test_the_schema_refuses_an_overlapping_pair(db, make_worker):
    """Invariant 9: the rule lives in the schema too. The CHECK has a Ukrainian
    sentence registered, because a person WILL eventually see it."""
    from sqlalchemy.exc import IntegrityError

    from main import CONSTRAINT_MESSAGES

    assert (
        CONSTRAINT_MESSAGES["ck_workers_permission_overlap"]
        == "Право не може бути водночас наданим і знятим"
    )

    worker = await make_worker(role="worker")
    worker.granted_permissions = [PANEL]
    worker.revoked_permissions = [PANEL]
    with pytest.raises(IntegrityError) as e:
        await db.flush()
    assert "ck_workers_permission_overlap" in str(e.value)


async def test_the_payload_ships_the_rights_grouped_with_their_prerequisites(db, make_worker):
    """«Ч-2» / «Ч-3»: the server owns the grouping and the hints' data.

    Every right arrives once, in group order, naming its group and what it
    requires; the groups arrive beside them with the two card switches in the
    first one; and the person's own rank and refused grants travel too, so the
    rank-5 and programmer rows are grey with the server's own sentence.
    """
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")

    payload = await worker_rights_payload(db, worker.id, director)

    rows = payload["all_permissions"]
    assert sorted(r["code"] for r in rows) == sorted(p.value for p in Permission)
    assert {"code", "label", "group", "order", "requires", "condition_uk"} <= set(rows[0])
    groups = payload["permission_groups"]
    assert groups[0]["code"] == "attendance"
    assert [f["code"] for f in groups[0]["flags"]] == ["can_mark_self"]
    panel = next(g for g in groups if g["code"] == "control_panel")
    assert panel["notes"][0]["label"] == "Розподіл"
    assert payload["rank"] == 0
    assert "ключ обслуговування" in payload["blocked"]["view_as_other"]
    assert "ключ обслуговування" in payload["blocked"]["erase_labels"]
    assert "Програміст" in payload["blocked"]["assign_external_posts"]


async def test_a_programmer_card_blocks_nothing(db, make_worker):
    """The rank-5 keys and the programmer's pair are open on a programmer's card.

    The one row greyed there is the external-only right («ЗВ-4»): it belongs on
    an outside partner's bundle and is never one person's deviation.
    """
    programmer = await make_worker(role="programmer")
    other = await make_worker(role="programmer")

    payload = await worker_rights_payload(db, other.id, programmer)

    assert set(payload["blocked"]) == {Permission.VIEW_FLOOR.value}


# «БХ-2c» review: a right the hard pair holds back. `hr` holds both pay rights
# by its bundle; with the payroll revoked personally, the pay rules are stored
# on and do not act. The tab reads them from `not_acting`, and a press there
# compares the stored switch, never `effective`.
RULES = Permission.MANAGE_PAY_RATES.value
PAYROLL = Permission.EXPORT_SALARY.value


async def _person_journal(db, worker_id: int) -> list[str]:
    rows = await db.execute(
        select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == worker_id)
    )
    return list(rows.scalars().all())


async def _rules_held_back(make_worker) -> Worker:
    person = await make_worker(role="hr", revoked_permissions=[PAYROLL])
    assert Permission.MANAGE_PAY_RATES not in permissions_for(person)
    return person


async def test_a_right_the_pair_holds_back_is_reported_as_not_acting(db, make_worker):
    director = await make_worker(role="super_admin")
    person = await _rules_held_back(make_worker)

    payload = await worker_rights_payload(db, person.id, director)

    assert RULES not in payload["effective"]
    assert PAYROLL not in payload["effective"]
    assert payload["not_acting"] == [RULES]
    ordinary = await worker_rights_payload(db, (await make_worker(role="hr")).id, director)
    assert ordinary["not_acting"] == []


async def test_pressing_a_held_back_right_on_is_a_no_op_that_writes_nothing(db, make_worker):
    """The reviewer's case: the right is already in the base, nothing to do."""
    director = await make_worker(role="super_admin")
    person = await _rules_held_back(make_worker)

    result = await set_worker_permission(db, person.id, RULES, True, director)

    assert result == {"changed": False, "sessions_ended": 0}
    assert await _journal(db) == []
    assert await _person_journal(db, person.id) == []
    assert person.granted_permissions in (None, [])
    assert person.revoked_permissions == [PAYROLL]


async def test_switching_a_held_back_right_off_and_on_again_is_stored_and_journalled(
    db, make_worker
):
    director = await make_worker(role="super_admin")
    person = await _rules_held_back(make_worker)
    db.add(_session(person, "held-back-keeps-this-one"))
    await db.flush()
    version = person.token_version or 0

    off = await set_worker_permission(db, person.id, RULES, False, director)

    assert off["changed"] is True
    assert RULES in off["revoked"]
    assert off["sessions_ended"] == 0, "нічого, що діяло, не забрано"
    assert (person.token_version or 0) == version
    assert off["not_acting"] == []
    assert await _journal(db) == [
        f"Знято право «Ставки та правила оплати»: {person.full_name} (окремо від посади)"
    ]

    on = await set_worker_permission(db, person.id, RULES, True, director)

    assert on["changed"] is True
    assert RULES not in on["revoked"]
    assert RULES not in on["effective"]
    assert on["not_acting"] == [RULES]
    assert sorted(await _journal(db)) == sorted(
        [
            f"Знято право «Ставки та правила оплати»: {person.full_name} (окремо від посади)",
            f"Надано право «Ставки та правила оплати»: {person.full_name} (окремо від посади)",
        ]
    )
    assert len(await _person_journal(db, person.id)) == 2


async def test_giving_the_payroll_back_brings_the_rules_back(db, make_worker):
    director = await make_worker(role="super_admin")
    person = await _rules_held_back(make_worker)

    result = await set_worker_permission(db, person.id, PAYROLL, True, director)

    assert result["changed"] is True
    assert {PAYROLL, RULES} <= set(result["effective"])
    assert result["not_acting"] == []


async def test_revoking_the_payroll_ends_sessions_and_holds_the_rules_back(db, make_worker):
    director = await make_worker(role="super_admin")
    person = await make_worker(role="hr")
    db.add(_session(person, "payroll-revoke-ends-this-one"))
    await db.flush()

    result = await set_worker_permission(db, person.id, PAYROLL, False, director)

    assert result["changed"] is True
    assert result["sessions_ended"] == 1
    assert person.token_version == 1
    assert RULES not in result["effective"]
    assert result["not_acting"] == [RULES]


async def test_an_ordinary_double_click_writes_once_each_way(db, make_worker):
    """The stored-switch test keeps the old guarantees on an ordinary right."""
    director = await make_worker(role="super_admin")
    worker = await make_worker(role="worker")

    first = await set_worker_permission(db, worker.id, PANEL, True, director)
    again = await set_worker_permission(db, worker.id, PANEL, True, director)
    assert first["changed"] is True
    assert again == {"changed": False, "sessions_ended": 0}

    off = await set_worker_permission(db, worker.id, PANEL, False, director)
    off_again = await set_worker_permission(db, worker.id, PANEL, False, director)
    assert off["changed"] is True
    assert off_again == {"changed": False, "sessions_ended": 0}

    assert sorted(await _journal(db)) == sorted(
        [
            f"Надано право «Відкриває панель керування»: {worker.full_name} (окремо від посади)",
            f"Знято право «Відкриває панель керування»: {worker.full_name} (окремо від посади)",
        ]
    )
    assert worker.granted_permissions == [] and worker.revoked_permissions == []
