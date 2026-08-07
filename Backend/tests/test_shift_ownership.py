# -*- coding: utf-8 -*-
"""
IDOR у змінах.

`PUT /shift/{shift_id}/attendance/{worker_id}` мав перевірку права, але не
перевірку власності: будь-який бригадир міг переписати табель чужої зміни.
Табель напряму годує зведення в scheduler_service.execute_export_for_date,
тобто зарплату — це не косметичний баг.
"""
import pytest

pytestmark = pytest.mark.db

ATTENDANCE_BODY = {"is_present": True, "hours": 8, "minutes": 30, "absence_reason": None}


async def test_foreman_can_edit_their_own_shift(client, make_worker, make_shift, auth_cookie):
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(foreman)

    resp = await client.put(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}",
        json=ATTENDANCE_BODY,
        headers=auth_cookie(foreman),
    )
    assert resp.status_code == 200


async def test_foreman_cannot_edit_someone_elses_shift(client, make_worker, make_shift, auth_cookie):
    owner = await make_worker(role="sub_admin")
    intruder = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(owner)

    resp = await client.put(
        f"/api/v1/foreman/shift/{shift.id}/attendance/{worker.id}",
        json=ATTENDANCE_BODY,
        headers=auth_cookie(intruder),
    )
    assert resp.status_code == 403, "чужий бригадир переписав табель"


async def test_foreman_cannot_add_output_to_someone_elses_shift(
    client, make_worker, make_shift, auth_cookie
):
    owner = await make_worker(role="sub_admin")
    intruder = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(owner)

    resp = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/log",
        json={
            "worker_id": worker.id,
            "battery_name": "PRO-TEST",
            "task_type": "Пайка",
            "amount": 5,
            "time_period": "MORNING",
            "is_defect": False,
        },
        headers=auth_cookie(intruder),
    )
    assert resp.status_code == 403


async def test_foreman_cannot_close_someone_elses_shift(
    client, make_worker, make_shift, auth_cookie
):
    owner = await make_worker(role="sub_admin")
    intruder = await make_worker(role="sub_admin")
    shift = await make_shift(owner)

    resp = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/close",
        headers=auth_cookie(intruder),
    )
    assert resp.status_code == 403


async def test_readonly_shift_is_not_enumerable_by_a_worker(
    client, make_worker, make_shift, auth_cookie
):
    """
    Звіт містить поіменні причини відсутності — лікарняні, відгули, прогули.
    Перебором цілого числа його колись читав будь-хто без cookie взагалі.
    """
    foreman = await make_worker(role="sub_admin")
    nosy = await make_worker(role="worker")
    shift = await make_shift(foreman)

    resp = await client.get(
        f"/api/v1/foreman/shift/{shift.id}/readonly",
        headers=auth_cookie(nosy),
    )
    assert resp.status_code == 403
