"""
Labels for a trainee — a print that belongs to nobody.

A trainee turns up for a trial day, builds batteries, and has no worker card:
a trial day is not a hire, so nobody registers them. The labels still have to
carry a number, so the senior types one by hand and the print row is written
with worker_id NULL, printed_by_id naming who pressed the button, and
trainee_code saying which trainee it was for.

Three things are worth pinning here, each of which would be invisible until it
reached the shop floor or the director's journal: the prefix on the label («Ст»
and not «С», or a trainee's labels get mixed up with a welder's on the rack),
who is allowed to invent a number at all, and the fact that a row without a
worker survives the reports instead of being quietly dropped by an inner join.
"""

import pytest
from sqlalchemy import select

from core.role_registry import BUILTIN_ROLES
from core.security import Permission
from database.models import PrintLog
from services import admin_service, director_service
from services.printer_service import generate_ezpl_command, print_queue, trainee_code

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db


# --------------------------------------------------------------------------
# What lands on the paper
# --------------------------------------------------------------------------


def test_a_trainee_label_is_told_apart_from_a_welders():
    """
    The prefix used to be `"Св" if welder else "П"`, so every role that was not
    a welder printed as a solderer — a third kind of label could not exist. Two
    glyphs, and the second one is what a person on the shop floor reads: «Ст»
    against «Св» at arm's length, which is why the trainee prefix is not «С».
    """
    _, final_text = generate_ezpl_command("021", "trainee", amount=1)
    assert final_text == "Ст_021"


def test_the_older_prefixes_are_untouched():
    assert generate_ezpl_command("007", "welder", amount=1)[1] == "Св_007"
    assert generate_ezpl_command("012", "solderer", amount=1)[1] == "П_012"


def test_an_unknown_role_still_prints_something():
    # The fallback that has always been there: better a label with the wrong
    # prefix than a KeyError between a person and their printer.
    assert generate_ezpl_command("003", "packer", amount=1)[1] == "П_003"


@pytest.mark.parametrize(("typed", "printed"), [(1, "001"), (21, "021"), (999, "999")])
def test_the_number_is_padded_like_a_workers_code(typed, printed):
    # «21» on the screen, «021» on the label — the two kinds hang on the same
    # rack, and a worker's code has always been three digits.
    assert trainee_code(typed) == printed


def test_trainee_labels_stay_cp1251():
    # «Ст» is Cyrillic, and the printer speaks cp1251: decoding strictly IS the
    # assertion. A prefix that cannot be encoded prints as mojibake, and nobody
    # finds out until the labels are on batteries.
    data, _ = generate_ezpl_command("021", "trainee", amount=2, start_from=4)
    text = data.decode("cp1251")
    for counter in ("4", "5"):
        assert f",0,0,{counter}\r\n" in text


# --------------------------------------------------------------------------
# Who may invent a number
# --------------------------------------------------------------------------


def test_the_right_belongs_to_the_people_who_meet_trainees():
    """
    The owner's list: the two seniors, the foreman and «Директор». Not hr, who
    never stands at a printer, and not an ordinary worker — PRINT_LABELS is
    theirs for their OWN labels, while a trainee number is somebody else's,
    typed by hand.

    «Керівник зміни» joined the list in «Ж-1b» (05.09.2026) by holding it in
    shape A. It belongs there for the reason the seniors do: a trainee turns up
    for a trial day and somebody standing on the floor has to put a number on
    what they build, and the person running the shift is the last of them who
    could not.

    This pins the map that SHIPS. The live one is data the director edits, so
    after a deploy this is the floor, not the ceiling.
    """
    for code in ("senior", "sub_admin", "super_admin", "shift_lead"):
        assert Permission.PRINT_TRAINEE_LABELS in BUILTIN_ROLES[code].permissions, code
    for code in ("worker", "hr"):
        assert Permission.PRINT_TRAINEE_LABELS not in BUILTIN_ROLES[code].permissions, code


async def test_a_senior_prints_for_a_trainee(client, db, make_worker, auth_cookie):
    senior = await make_worker("senior", full_name="Старший паяльщик")

    res = await client.post(
        "/api/v1/print/trainee",
        json={"trainee_number": 21, "amount": 5, "start_from": 1},
        headers=auth_cookie(senior),
    )

    assert res.status_code == 200, res.text
    assert "021" in res.json()["message"]

    job = print_queue.get_nowait()
    assert job["role"] == "trainee"
    assert job["unique_code"] == "021"
    assert job["amount"] == 5

    log = (await db.execute(select(PrintLog).where(PrintLog.trainee_code == "021"))).scalar_one()
    # The three halves of the record: nobody it belongs to, somebody who is
    # answerable for it, and the number that makes it a trainee's at all.
    assert log.worker_id is None
    assert log.printed_by_id == senior.id
    assert log.role == "trainee"
    assert log.amount == 5


async def test_an_ordinary_worker_cannot(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    res = await client.post(
        "/api/v1/print/trainee",
        json={"trainee_number": 1, "amount": 1},
        headers=auth_cookie(worker),
    )
    assert res.status_code == 403, res.text


@pytest.mark.parametrize(
    "payload",
    [
        {"trainee_number": 0, "amount": 1},
        {"trainee_number": 1000, "amount": 1},
        {"trainee_number": -3, "amount": 1},
        {"trainee_number": 1, "amount": 0},
        {"trainee_number": 1, "amount": 1001},
        {"trainee_number": 1, "amount": 1, "start_from": 0},
    ],
)
async def test_the_bounds_are_refused(client, make_worker, auth_cookie, payload):
    """
    The number is interpolated into the EZPL stream, which is a line protocol:
    a newline inside a field would start a new command to the printer. An int
    cannot carry one, and 999 is where the three-digit label stops. The amount
    is bounded for the older reason — a thousand labels is already a full roll.
    """
    senior = await make_worker("senior")
    res = await client.post("/api/v1/print/trainee", json=payload, headers=auth_cookie(senior))
    assert res.status_code == 422, res.text


# --------------------------------------------------------------------------
# What the director sees afterwards
# --------------------------------------------------------------------------


async def test_the_print_matrix_keeps_a_row_that_belongs_to_nobody(db, make_worker):
    """
    The matrix answers "who printed, and for whom". It used to join `workers`
    inline, so a print for a trainee — worker_id NULL — dropped out of the
    answer entirely: the director would see the senior's labels missing and
    have no way at all to check how many were run off.
    """
    senior = await make_worker("senior", full_name="Старший зварник")
    db.add(
        PrintLog(
            worker_id=None, printed_by_id=senior.id, role="trainee", trainee_code="021", amount=7
        )
    )
    await db.flush()

    data = await director_service.get_print_analytics(db)

    row = next(r for r in data["print_matrix"] if r["author"] == "Старший зварник")
    assert {"target": "Стажер 021", "amount": 7} in row["printed_for"]
    assert data["worker_totals"]["Стажер 021"]["total"] == 7


async def test_the_export_names_the_trainee(db, make_worker):
    """«Видалений/Невідомий» is the honest answer for a worker who was deleted.
    For a trainee it is a wrong one: it sends the director looking through the
    staff list for somebody who was never in it."""
    senior = await make_worker("senior")
    db.add(
        PrintLog(
            worker_id=None, printed_by_id=senior.id, role="trainee", trainee_code="042", amount=3
        )
    )
    await db.flush()

    frame = await admin_service.get_logs_dataframe(db)
    row = frame[frame["Код співробітника"] == "042"].iloc[0]

    assert row["Співробітник"] == "Стажер 042"
    assert row["Роль"] == "Стажер"
