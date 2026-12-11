"""Who changes how the plant pays («БХ-2a», 10.12.2026).

`export_salary` opened both who pays and how the plant pays, so «Бухгалтер»,
who pays by the rules and never writes them, could also price a rate,
re-price one person and move the premium settings and «Виплати ведуться з».
Since e4b8c2f6a917 those writes ask for `manage_pay_rates`; the reads, paying a
day, voiding it, the premium receipt and its void stay on `export_salary`.

Pinned here: the right's place among the others, the code floor matching the
seed, the accountant refused every moved write while every other holder of the
payroll still writes, the refusal under view-as unchanged, and the migration
on a filled database -- a hand-made bundle, a personal grant and a personal
revoke of `export_salary`. Since «БХ-2c» (11.12.2026) also the one enforced
pair: `manage_pay_rates` does not act without `export_salary`, whichever way
the payroll went missing, and comes back with it.
"""

import importlib.util
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text

from api.routers.director import RATE_OVERRIDE_REFUSAL
from core.permissions import (
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    PERMISSION_REQUIRES,
    Permission,
)
from core.role_registry import BUILTIN_ROLES, OWNERS_ONLY_PERMISSIONS, refresh_roles
from core.security import VIEW_AS_WRITE_REFUSAL, permissions_for
from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Role, RolePermission, Shift, WorkerPayRate
from services import premium
from services.pay_rates import payroll_settings

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

RIGHT = Permission.MANAGE_PAY_RATES
REFUSAL = "Відмова в доступі. Потрібне право: manage_pay_rates"
RATES = "/api/v1/director/pay-rates"
PAYOUTS_SETTINGS = "/api/v1/director/payments/settings"
PREMIUM_SETTINGS = "/api/v1/director/premiums/settings"
PERSON_RATE = "/api/v1/admin/worker/{id}/pay-rate"
PAY = "/api/v1/director/payments/worker/{id}"
VOID = "/api/v1/director/payments/payout/{id}"
PREMIUM_PAY = "/api/v1/director/premiums/worker/{id}"
PREMIUM_VOID = "/api/v1/director/premiums/payout/{id}/void"
VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load_migration():
    path = VERSIONS / "e4b8c2f6a917_manage_pay_rates_right.py"
    spec = importlib.util.spec_from_file_location("e4b8c2f6a917_manage_pay_rates", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load_migration()


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def holders(db) -> set[str]:
    rows = await db.execute(
        text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
        {"r": RIGHT.value},
    )
    return set(rows.scalars())


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The session and the view-as mode live in Redis; a pooled connection must
    not outlive this test's event loop (`test_view_as.py`)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


def moved_writes(rate_id: int, person_id: int) -> list[tuple[str, str, dict]]:
    """Every write that moved, with a body that would pass validation."""
    today = today_kyiv().isoformat()
    later = (today_kyiv() + timedelta(days=30)).isoformat()
    return [
        ("POST", RATES, {"label": "Нова", "amount": "160.00", "valid_from": today}),
        ("PATCH", f"{RATES}/{rate_id}", {"label": "Інша назва"}),
        ("POST", f"{RATES}/{rate_id}/amounts", {"amount": "170.00", "valid_from": later}),
        ("DELETE", f"{RATES}/{rate_id}/amounts/{later}", {}),
        ("POST", f"{RATES}/{rate_id}/retire", {}),
        ("POST", f"{RATES}/{rate_id}/restore", {}),
        ("POST", f"{RATES}/{rate_id}/make-default", {}),
        ("PUT", PAYOUTS_SETTINGS, {"payouts_from": today}),
        ("PUT", PREMIUM_SETTINGS, {"coefficient": "1.30", "threshold": 105}),
        ("POST", PERSON_RATE.format(id=person_id), {"amount": "190.00", "valid_from": later}),
        ("DELETE", f"{PERSON_RATE.format(id=person_id)}/{later}", {}),
    ]


# ---------------------------------------------------------------------------
# The right and the code floor
# ---------------------------------------------------------------------------


async def test_the_right_sits_beside_the_payroll_and_needs_it():
    assert PERMISSION_LABELS[RIGHT] == "Ставки та правила оплати"
    group = next(g for g in PERMISSION_GROUPS if RIGHT in g.members)
    members = list(group.members)
    assert members[members.index(Permission.EXPORT_SALARY) + 1] is RIGHT
    assert PERMISSION_REQUIRES[RIGHT] == (
        Permission.ACCESS_CONTROL_PANEL,
        Permission.EXPORT_SALARY,
    )
    assert RIGHT not in OWNERS_ONLY_PERMISSIONS
    assert RIGHT.value == MIGRATION.MANAGE_PAY_RATES
    assert Permission.EXPORT_SALARY.value == MIGRATION.EXPORT_SALARY


async def test_every_builtin_payroll_holder_but_the_accountant_writes_the_rules():
    """The split took a capability from «Бухгалтер» alone: every other builtin
    holding `export_salary` keeps both, which is what the seed does to the
    database and what the code floor must say after a database blip."""
    payers = {c for c, r in BUILTIN_ROLES.items() if Permission.EXPORT_SALARY in r.permissions}
    writers = {c for c, r in BUILTIN_ROLES.items() if RIGHT in r.permissions}
    assert writers == {"super_admin", "programmer", "shift_lead", "hr"}
    assert payers - writers == {MIGRATION.ACCOUNTANT}
    assert writers <= payers


# ---------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------


async def test_the_accountant_is_refused_every_moved_write_by_the_right_it_names(
    client, db, make_worker, auth_cookie
):
    accountant = await make_worker("accountant", specialization="accountant")
    person = await make_worker("worker", specialization="solderer")
    rate_id = await one(db, "SELECT id FROM pay_rates ORDER BY id LIMIT 1")
    assert RIGHT not in permissions_for(accountant)
    assert Permission.EXPORT_SALARY in permissions_for(accountant)
    headers = auth_cookie(accountant)

    for method, url, body in moved_writes(rate_id, person.id):
        res = await client.request(method, url, json=body, headers=headers)
        assert res.status_code == 403, (method, url, res.text)
        assert res.json()["detail"] == REFUSAL, (method, url)


async def test_the_accountant_still_reads_the_rates_and_the_settings(
    client, make_worker, auth_cookie
):
    accountant = await make_worker("accountant", specialization="accountant")
    person = await make_worker("worker", specialization="solderer")
    headers = auth_cookie(accountant)

    for url in (RATES, PREMIUM_SETTINGS, PERSON_RATE.format(id=person.id)):
        res = await client.get(url, headers=headers)
        assert res.status_code == 200, (url, res.text)


@pytest.mark.parametrize("role", ["super_admin", "programmer", "shift_lead", "hr"])
async def test_every_other_payroll_holder_still_writes_the_rules(
    client, make_worker, auth_cookie, role
):
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    person_id = person.id
    headers = auth_cookie(actor)
    later = (today_kyiv() + timedelta(days=30)).isoformat()

    made = await client.post(
        RATES,
        json={
            "label": f"Ставка {uuid.uuid4().hex[:6]}",
            "amount": "165.00",
            "valid_from": today_kyiv().isoformat(),
        },
        headers=headers,
    )
    assert made.status_code == 201, made.text
    stored = (await client.get(PREMIUM_SETTINGS, headers=headers)).json()["data"]
    premium = await client.put(
        PREMIUM_SETTINGS,
        json={k: stored[k] for k in ("coefficient", "threshold", "premium_from")},
        headers=headers,
    )
    assert premium.status_code == 200, premium.text
    payouts = await client.put(PAYOUTS_SETTINGS, json={"payouts_from": None}, headers=headers)
    assert payouts.status_code == 200, payouts.text
    personal = await client.post(
        PERSON_RATE.format(id=person_id),
        json={"amount": "190.00", "valid_from": later},
        headers=headers,
    )
    assert personal.status_code == 200, personal.text


async def test_a_view_as_write_is_refused_exactly_as_before(
    client, db, make_worker, device_cookie, fresh_redis_connections
):
    """The gate moved; the view-as refusal did not -- it is method-wide."""
    actor = await make_worker("programmer", full_name="Петренко Петро")
    worn_person = await make_worker("hr", full_name="Облік Чужий")
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{worn_person.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

    for url, body in (
        (PREMIUM_SETTINGS, {"coefficient": "1.30", "threshold": 105}),
        (PAYOUTS_SETTINGS, {"payouts_from": None}),
    ):
        res = await client.put(url, json=body, headers=worn)
        assert res.status_code == 403, (url, res.text)
        assert res.json()["detail"] == VIEW_AS_WRITE_REFUSAL


# ---------------------------------------------------------------------------
# The review's fixes: a typed rate, and the accountant still pays and voids
# ---------------------------------------------------------------------------


async def a_worked_day(db, make_worker):
    """One closed eight-hour day two days back, owed to a solderer."""
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", specialization="solderer")
    day = today_kyiv() - timedelta(days=2)
    shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=person.id,
            is_present=True,
            hours=8,
            minutes=0,
            spec_code="solderer",
        )
    )
    await db.flush()
    return person, day


async def payouts_of(db, person_id: int) -> int:
    return await one(db, "SELECT count(*) FROM payouts WHERE worker_id = :id", id=person_id)


async def test_a_typed_rate_without_the_rules_right_is_refused_and_writes_nothing(
    client, db, make_worker, auth_cookie
):
    """A typed amount re-prices the days and the receipt freezes it «вручну»:
    a rate change, so the payer alone may not make it."""
    accountant = await make_worker("accountant", specialization="accountant")
    person, day = await a_worked_day(db, make_worker)
    person_id = person.id

    res = await client.post(
        PAY.format(id=person_id),
        json={"work_dates": [day.isoformat()], "rate_override": "200.00"},
        headers=auth_cookie(accountant),
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == RATE_OVERRIDE_REFUSAL
    assert "«Ставки та правила оплати»" in RATE_OVERRIDE_REFUSAL
    assert await payouts_of(db, person_id) == 0


async def test_the_accountant_pays_at_the_list_rates_and_voids_the_payment(
    client, db, make_worker, auth_cookie
):
    accountant = await make_worker("accountant", specialization="accountant")
    assert Permission.EXPORT_SALARY in permissions_for(accountant)
    assert RIGHT not in permissions_for(accountant)
    person, day = await a_worked_day(db, make_worker)
    headers = auth_cookie(accountant)

    paid = await client.post(
        PAY.format(id=person.id),
        json={"work_dates": [day.isoformat()], "rate_override": None},
        headers=headers,
    )
    assert paid.status_code == 200, paid.text
    assert "вручну" not in paid.json()["rates"]
    voided = await client.delete(VOID.format(id=paid.json()["payout_id"]), headers=headers)
    assert voided.status_code == 200, voided.text


async def test_a_rules_holder_pays_at_a_typed_rate(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    assert {RIGHT, Permission.EXPORT_SALARY} <= set(permissions_for(lead))
    person, day = await a_worked_day(db, make_worker)
    person_id = person.id

    paid = await client.post(
        PAY.format(id=person_id),
        json={"work_dates": [day.isoformat()], "rate_override": "200.00"},
        headers=auth_cookie(lead),
    )

    assert paid.status_code == 200, paid.text
    assert paid.json()["rates"].startswith("ставка вручну")
    assert await payouts_of(db, person_id) == 1


async def test_the_accountant_pays_a_premium_and_voids_it(client, db, make_worker, auth_cookie):
    from test_premium import a_day, ago

    accountant = await make_worker("accountant", specialization="accountant")
    assert RIGHT not in permissions_for(accountant)
    person = await make_worker("worker", specialization="welder")
    foreman = await make_worker("sub_admin")
    db.add(WorkerPayRate(worker_id=person.id, amount=Decimal("150"), valid_from=ago(90)))
    row = await payroll_settings(db)
    row.premium_from = ago(30)
    row.premium_coefficient = Decimal("1.30")
    row.piece_bonus_threshold = 105
    await db.flush()
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    expected = (await premium.person(db, person.id, ago(1)))["period"]["amount"]
    headers = auth_cookie(accountant)

    paid = await client.post(
        PREMIUM_PAY.format(id=person.id),
        json={"date_to": ago(1).isoformat(), "expected_amount": expected},
        headers=headers,
    )
    assert paid.status_code == 200, paid.text
    receipt = paid.json()["data"]["receipt"]["id"]
    voided = await client.post(
        PREMIUM_VOID.format(id=receipt), json={"reason": "не той день"}, headers=headers
    )
    assert voided.status_code == 200, voided.text


# ---------------------------------------------------------------------------
# The migration on a filled database
# ---------------------------------------------------------------------------


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def granted(db, worker_id: int) -> list[str]:
    return await one(db, "SELECT granted_permissions FROM workers WHERE id = :id", id=worker_id)


async def revoked(db, worker_id: int) -> list[str]:
    return await one(db, "SELECT revoked_permissions FROM workers WHERE id = :id", id=worker_id)


async def test_the_seed_reaches_every_payroll_bundle_but_the_builtin_accountant(db):
    """At head: every bundle holding export_salary holds the new right, the
    builtin «Бухгалтер» excepted -- post bundles and hand-made ones included."""
    payers = set(
        (
            await db.execute(
                text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
                {"r": Permission.EXPORT_SALARY.value},
            )
        ).scalars()
    )
    assert "accountant" in payers
    assert await holders(db) == payers - {"accountant"}


async def test_a_hand_made_bundle_and_a_personal_grant_get_the_right(db, make_worker):
    db.add(
        Role(
            code="payroll_desk",
            label_uk="Розрахунковий стіл",
            rank=4,
            display_order=960,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    await db.flush()
    for code in (Permission.ACCESS_CONTROL_PANEL, Permission.EXPORT_SALARY):
        db.add(RolePermission(role_code="payroll_desk", permission_code=code.value))
    await db.flush()
    cashier = await make_worker("worker", granted_permissions=[Permission.EXPORT_SALARY.value])
    clerk = await make_worker("hr", revoked_permissions=[Permission.EXPORT_SALARY.value])
    accountant = await make_worker("accountant", specialization="accountant")

    await downgrade(db)
    assert await holders(db) == set()
    await upgrade(db)

    assert "payroll_desk" in await holders(db)
    assert "accountant" not in await holders(db)
    assert await granted(db, cashier.id) == [Permission.EXPORT_SALARY.value, RIGHT.value]
    # The HR bundle got the right; her revoked export_salary takes it along, so
    # she does not wake up writing the rates she cannot read.
    assert await revoked(db, clerk.id) == [Permission.EXPORT_SALARY.value, RIGHT.value]
    assert await granted(db, accountant.id) == []
    await refresh_roles(db)
    await db.refresh(cashier)
    assert RIGHT in permissions_for(cashier)


async def test_down_strips_both_arrays_and_up_twice_adds_nothing(db, make_worker):
    before = await holders(db)
    holder = await make_worker(
        "worker", granted_permissions=[RIGHT.value, Permission.PRINT_LABELS.value]
    )
    refuser = await make_worker("worker", revoked_permissions=[RIGHT.value])

    await downgrade(db)
    assert await holders(db) == set()
    assert await granted(db, holder.id) == [Permission.PRINT_LABELS.value]
    assert await revoked(db, refuser.id) == []

    await upgrade(db)
    assert await holders(db) == before
    bundle = {"right": RIGHT.value, "pays": Permission.EXPORT_SALARY.value}
    assert await one(db, MIGRATION.BUNDLE_ARM, **bundle, accountant=MIGRATION.ACCOUNTANT) == 0
    assert await one(db, MIGRATION.GRANT_ARM, **bundle) == 0
    assert await one(db, MIGRATION.REVOKE_ARM, **bundle) == 0
    assert await holders(db) == before


# ---------------------------------------------------------------------------
# «БХ-2c»: the rules do not act without the payroll (`HARD_REQUIRES`)
# ---------------------------------------------------------------------------

SESSION = "/api/v1/foreman/check-session"


async def a_rules_desk(db) -> str:
    """A hand-made bundle holding the rules and the door, without the payroll."""
    code = f"rules_{uuid.uuid4().hex[:6]}"
    db.add(
        Role(
            code=code,
            label_uk=f"Стіл правил {code}",
            rank=4,
            display_order=961,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    await db.flush()
    for right in (Permission.ACCESS_CONTROL_PANEL, RIGHT):
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


async def test_a_personal_revoke_of_the_payroll_takes_the_rules_along(
    client, db, make_worker, auth_cookie
):
    """The director's word about one person and money holds on every route:
    the bundle still holds both rights, the person holds neither."""
    clerk = await make_worker("hr", revoked_permissions=[Permission.EXPORT_SALARY.value])
    rate_id = await one(db, "SELECT id FROM pay_rates ORDER BY id LIMIT 1")
    assert {RIGHT, Permission.EXPORT_SALARY} <= set(BUILTIN_ROLES["hr"].permissions)
    held = permissions_for(clerk)
    assert RIGHT not in held
    assert Permission.EXPORT_SALARY not in held

    renamed = {"label": f"Ставка {uuid.uuid4().hex[:6]}"}
    refused = await client.patch(f"{RATES}/{rate_id}", json=renamed, headers=auth_cookie(clerk))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == REFUSAL

    session = await client.get(SESSION, headers=auth_cookie(clerk))
    assert session.status_code == 200, session.text
    listed = set(session.json()["permissions"])
    assert RIGHT.value not in listed
    assert Permission.EXPORT_SALARY.value not in listed

    # The revoke lifted: both rights are back, and nothing else was written.
    clerk.revoked_permissions = []
    await db.flush()
    assert {RIGHT, Permission.EXPORT_SALARY} <= set(permissions_for(clerk))
    allowed = await client.patch(f"{RATES}/{rate_id}", json=renamed, headers=auth_cookie(clerk))
    assert allowed.status_code == 200, allowed.text
    session = await client.get(SESSION, headers=auth_cookie(clerk))
    assert {RIGHT.value, Permission.EXPORT_SALARY.value} <= set(session.json()["permissions"])


async def test_the_rules_on_a_bundle_act_with_a_personal_payroll_grant(db, make_worker):
    code = await a_rules_desk(db)
    desk = await make_worker(code, granted_permissions=[Permission.EXPORT_SALARY.value])

    assert {RIGHT, Permission.EXPORT_SALARY} <= set(permissions_for(desk))


async def test_the_rules_on_a_bundle_without_the_payroll_do_not_act(db, make_worker):
    code = await a_rules_desk(db)
    desk = await make_worker(code)

    held = permissions_for(desk)
    assert RIGHT not in held
    # The door the bundle holds is untouched: only the pair is enforced.
    assert Permission.ACCESS_CONTROL_PANEL in held
