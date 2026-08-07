# -*- coding: utf-8 -*-
"""
Головний регресійний тест проєкту: лист «Виробіток» у денному звіті.

Півроку експорт віддавав його порожнім. Причина — внутрішнє з'єднання
WorkLog → ProductionOrder по колонці order_id, яку бригадирська панель
ніколи не заповнює (вона nullable). Тобто кожен запис виробітку, створений
штатним шляхом, мовчки випадав зі звіту. Помилки не було: був порожній лист.

Саме тому тест перевіряє не «функція не впала», а «рядки на місці й суми
збігаються».
"""
import pytest

from database.models import Attendance, WorkLog
from services.admin_service import get_daily_shift_data

pytestmark = pytest.mark.db


@pytest.fixture
async def closed_shift_with_output(db, make_worker, make_shift):
    """Закрита зміна: один працівник, дві порції виробітку й один брак."""
    foreman = await make_worker(role="sub_admin", full_name="Бригадир Тестовий")
    worker = await make_worker(role="worker", full_name="Пайщик Тестовий")
    shift = await make_shift(foreman, status="closed")

    db.add(Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0))
    db.add_all([
        # Обидва записи БЕЗ order_id — рівно так, як їх створює панель бригадира.
        WorkLog(shift_id=shift.id, worker_id=worker.id, battery_name="PRO-6S3P",
                task_type="Пайка", amount=7, time_period="MORNING", is_defect=False),
        WorkLog(shift_id=shift.id, worker_id=worker.id, battery_name="PRO-6S3P",
                task_type="Пайка", amount=3, time_period="EVENING", is_defect=False),
        WorkLog(shift_id=shift.id, worker_id=worker.id, battery_name="PRO-13S4P",
                task_type="Зварювання", amount=4, time_period="MORNING", is_defect=False),
    ])
    await db.flush()
    return shift, worker


async def test_output_sheet_is_not_empty(db, closed_shift_with_output):
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)

    assert logs, "лист «Виробіток» порожній — повернувся inner join по order_id"


async def test_output_rows_are_labelled_by_battery_when_there_is_no_order(
    db, closed_shift_with_output
):
    """
    Без замовлення рядок підписується назвою батареї, яку бригадир справді
    обрав. Порожній підпис зробив би звіт формально непорожнім і при цьому
    непридатним для звірки.
    """
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)
    labels = {row["Замовлення"] for row in logs}

    assert "PRO-6S3P" in labels
    assert "PRO-13S4P" in labels


async def test_identical_rows_are_summed_not_duplicated(db, closed_shift_with_output):
    shift, _ = closed_shift_with_output

    _attendance, logs = await get_daily_shift_data(db, shift.date)
    solder = [r for r in logs if r["Замовлення"] == "PRO-6S3P" and r["Тип роботи"] == "Пайка"]

    assert len(solder) == 1, "однакові записи мали злитися в один рядок"
    assert solder[0]["Кількість (шт)"] == 10, "7 + 3 має дати 10"


async def test_attendance_sheet_matches_the_shift(db, closed_shift_with_output):
    shift, worker = closed_shift_with_output

    attendance, _logs = await get_daily_shift_data(db, shift.date)
    names = {row["Працівник"] for row in attendance}

    assert worker.full_name in names
    row = next(r for r in attendance if r["Працівник"] == worker.full_name)
    assert row["Явка"] == "Так"
    assert "9 год" in row["Відпрацьовані години"]


async def test_output_of_a_deleted_worker_still_reaches_the_report(
    db, make_worker, make_shift
):
    """
    Працівника звільняють і видаляють, а його виробіток за зміну лишається
    і має потрапити у звіт: за нього нарахували зарплату. Внутрішнє
    з'єднання з Worker прибирало такі рядки без жодної помилки.
    """
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="closed")

    # worker_id = NULL — саме такий стан лишає ondelete="SET NULL".
    db.add(WorkLog(shift_id=shift.id, worker_id=None, battery_name="PRO-ГОСТ",
                   task_type="Пайка", amount=6, time_period="MORNING", is_defect=False))
    await db.flush()

    _attendance, logs = await get_daily_shift_data(db, shift.date)

    assert any(r["Працівник"] == "Видалений працівник" for r in logs), (
        "виробіток звільненого працівника зник зі звіту"
    )


async def test_draft_shifts_are_not_exported(db, make_worker, make_shift):
    """У звіт ідуть тільки закриті зміни: чернетку бригадир ще правитиме."""
    from fastapi import HTTPException

    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman, status="draft")

    with pytest.raises(HTTPException) as exc:
        await get_daily_shift_data(db, shift.date)
    assert exc.value.status_code == 404
