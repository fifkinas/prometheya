"""«Ж-15b»: whose marks, and whose names over them, each reader receives (24.12.2026).

The dossier's history route answered lines about a hidden person, and the names
of hidden authors, to every holder of `view_all_logs` -- the reader the journal
on the same card refuses. The rule now, by the journal's own predicate, on that
route and on every other that hands out marks or their authors person by
person:

1. nothing about a hidden person below the stealth gate, in the shape a person
   without lines answers;
2. a hidden author of a visible person's mark reads «приховано»;
3. one's own history is one's own whatever the flag.

`tests/test_attendance_doors.py` keeps the list of the readers itself.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from core.stealth import StealthMask, mask_authors
from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, AttendanceHistory

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

HIDDEN = "приховано"
HISTORY = "/api/v1/director/worker/{id}/attendance-history"
BOARD = "/api/v1/director/shifts/live-attendance"


@pytest.fixture
def auth_cookie(auth_cookie):
    """One cookie per person: a request expires every row the test holds."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def cast(db, make_worker, make_shift, auth_cookie):
    """A foreman below the gate, a shift lead at it, a hidden boss who marks people.

    Today holds two handed-in shifts, the hidden boss's and the foreman's own;
    both the visible and the hidden person are marked in the boss's.
    """
    people = {
        "foreman": await make_worker("sub_admin", full_name="Бригадир Нижній"),
        "lead": await make_worker("shift_lead", full_name="Керівник Верхній"),
        "boss": await make_worker("super_admin", full_name="Начальник Тихий", is_hidden=True),
        "seen": await make_worker("worker", full_name="Видимий Петро"),
        "unseen": await make_worker("worker", full_name="Невидимий Тарас", is_hidden=True),
    }
    shift = await make_shift(people["boss"], status="closed")
    own = await make_shift(people["foreman"], status="draft")
    for name in ("seen", "unseen"):
        db.add(
            Attendance(
                shift_id=shift.id,
                worker_id=people[name].id,
                is_present=True,
                hours=7,
                minutes=0,
                comment=f"нотатка про {name}",
                edited_by_id=people["boss"].id,
                locked_by_id=people["boss"].id,
                locked_at=now_kyiv(),
                marked_at=now_kyiv(),
            )
        )
        db.add(a_line(people[name].id, "Начальник Тихий"))
    await db.commit()
    out = {name: (person.id, person.unique_code) for name, person in people.items()}
    for person in people.values():
        await db.refresh(person)
        auth_cookie(person)
    return {"people": people, "ids": out, "shift": shift.id, "own": own.id}


def a_line(person_id: int, actor: str) -> AttendanceHistory:
    return AttendanceHistory(
        worker_id=person_id,
        work_date=today_kyiv(),
        actor_name=actor,
        action="reset",
        details="скинув явку - відміток не було",
        created_at=now_kyiv() - timedelta(minutes=5),
    )


async def read(client, cookie, url: str, **params) -> dict:
    res = await client.get(url, params=params, headers=cookie)
    assert res.status_code == 200, res.text
    return res.json()


# ---------------------------------------------------------------------------
# The dossier's «Зміни явки»
# ---------------------------------------------------------------------------


async def test_a_foreman_reads_nothing_about_a_hidden_person(client, cast, auth_cookie):
    cookie = auth_cookie(cast["people"]["foreman"])
    today = today_kyiv().isoformat()
    hidden, _ = cast["ids"]["unseen"]
    empty, _ = cast["ids"]["lead"]

    for params in ({}, {"day": today}, {"limit": 100}):
        about_hidden = await client.get(HISTORY.format(id=hidden), params=params, headers=cookie)
        about_nobody = await client.get(
            HISTORY.format(id=99_999_999), params=params, headers=cookie
        )
        without_lines = await client.get(HISTORY.format(id=empty), params=params, headers=cookie)
        assert about_hidden.status_code == about_nobody.status_code == 200
        assert about_hidden.text == about_nobody.text == without_lines.text
        assert about_hidden.json() == {"status": "success", "data": []}


async def test_a_foreman_reads_a_hidden_author_as_hidden(client, db, cast, auth_cookie):
    seen, _ = cast["ids"]["seen"]
    db.add(a_line(seen, "Бригадир Нижній"))
    await db.commit()

    data = (await read(client, auth_cookie(cast["people"]["foreman"]), HISTORY.format(id=seen)))[
        "data"
    ]

    assert sorted(line["actor_name"] for line in data) == ["Бригадир Нижній", HIDDEN]
    assert {line["details"] for line in data} == {"скинув явку - відміток не було"}


async def test_at_the_gate_the_whole_history_is_read(client, cast, auth_cookie):
    cookie = auth_cookie(cast["people"]["lead"])
    for name in ("seen", "unseen"):
        data = (await read(client, cookie, HISTORY.format(id=cast["ids"][name][0])))["data"]
        assert [line["actor_name"] for line in data] == ["Начальник Тихий"]


async def test_ones_own_history_is_read_whatever_the_flag(
    client, db, make_worker, cast, auth_cookie
):
    """A hidden reader below the gate: their own lines and their own name, not another's."""
    me = await make_worker("sub_admin", full_name="Бригадир Прихований", is_hidden=True)
    db.add(a_line(me.id, "Бригадир Прихований"))
    db.add(a_line(me.id, "Начальник Тихий"))
    await db.commit()
    await db.refresh(me)
    my_id, cookie = me.id, auth_cookie(me)

    data = (await read(client, cookie, HISTORY.format(id=my_id)))["data"]
    assert sorted(line["actor_name"] for line in data) == ["Бригадир Прихований", HIDDEN]

    others = await read(client, cookie, HISTORY.format(id=cast["ids"]["unseen"][0]))
    assert others["data"] == []


# ---------------------------------------------------------------------------
# The sweep: every other door that hands out marks or their authors
# ---------------------------------------------------------------------------


async def test_the_attendance_board_follows_the_same_rule(client, cast, auth_cookie):
    seen, unseen = cast["ids"]["seen"][0], cast["ids"]["unseen"][0]

    below = await read(client, auth_cookie(cast["people"]["foreman"]), BOARD)
    assert [row["worker_id"] for row in below["data"]] == [seen]
    [mark] = below["data"][0]["marks"]
    assert mark["foreman"] == mark["locked_by_name"] == HIDDEN
    assert mark["locked_by_id"] is None
    assert mark["hours"] == 7
    assert "Тихий" not in str(below) and "Невидимий" not in str(below)

    above = await read(client, auth_cookie(cast["people"]["lead"]), BOARD)
    assert {row["worker_id"] for row in above["data"]} == {seen, unseen}
    assert {row["marks"][0]["foreman"] for row in above["data"]} == {"Начальник Тихий"}
    assert {row["marks"][0]["locked_by_id"] for row in above["data"]} == {cast["ids"]["boss"][0]}


async def test_a_shift_read_only_follows_the_same_rule(client, cast, auth_cookie):
    url = f"/api/v1/foreman/shift/{cast['shift']}/readonly"

    below = await read(client, auth_cookie(cast["people"]["foreman"]), url)
    assert below["foreman_name"] == HIDDEN
    assert [row["worker_name"] for row in below["attendances"]] == ["Видимий Петро"]

    above = await read(client, auth_cookie(cast["people"]["lead"]), url)
    assert above["foreman_name"] == "Начальник Тихий"
    assert len(above["attendances"]) == 2


async def test_the_tablets_own_book_follows_the_same_rule(client, db, cast, auth_cookie):
    """A person hidden after the morning's mark leaves the book the tablet reads."""
    seen, unseen = cast["ids"]["seen"][0], cast["ids"]["unseen"][0]
    db.add(Attendance(shift_id=cast["own"], worker_id=unseen, is_present=True, hours=9, minutes=0))
    await db.commit()

    book = await read(
        client, auth_cookie(cast["people"]["foreman"]), "/api/v1/foreman/shift/current"
    )

    assert unseen not in {row["worker_id"] for row in book["attendances"]}
    assert seen in {row["worker_id"] for row in book["attendances"]}
    [mark] = book["others_marks"]
    [note] = book["others_comments"]
    assert (mark["worker_id"], mark["foreman_name"]) == (seen, HIDDEN)
    assert (note["worker_id"], note["foreman_name"]) == (seen, HIDDEN)
    assert "нотатка про unseen" not in str(book)


async def test_a_mark_the_book_withheld_outlives_the_hand_in(client, db, cast, auth_cookie):
    """The tablet sends back what it was shown: the hidden person's morning mark stays."""
    seen, unseen = cast["ids"]["seen"][0], cast["ids"]["unseen"][0]
    gone = cast["ids"]["lead"][0]
    db.add(Attendance(shift_id=cast["own"], worker_id=unseen, is_present=True, hours=6, minutes=0))
    db.add(Attendance(shift_id=cast["own"], worker_id=gone, is_present=True, hours=5, minutes=0))
    await db.commit()

    sent = await client.post(
        "/api/v1/foreman/sync-shift",
        headers=auth_cookie(cast["people"]["foreman"]),
        json={
            "shift_date": today_kyiv().isoformat(),
            "foreman_code": cast["ids"]["foreman"][1],
            "attendances": [{"worker_id": seen, "is_present": True, "hours": 8, "minutes": 0}],
            "work_logs": [],
        },
    )
    assert sent.status_code == 200, sent.text

    db.expire_all()
    kept = (
        await db.execute(
            select(Attendance.worker_id, Attendance.hours).where(
                Attendance.shift_id == cast["own"],
                Attendance.worker_id.in_([seen, unseen, gone]),
            )
        )
    ).all()
    # The person the book showed and the payload left out goes, as «Р-5» has it.
    assert sorted(kept) == sorted([(seen, 8), (unseen, 6)])


async def test_a_disagreement_about_a_hidden_person_answers_as_nobody(client, cast, auth_cookie):
    cookie = auth_cookie(cast["people"]["foreman"])
    url = f"/api/v1/foreman/shift/{cast['own']}/conflict-notice"
    said = [
        await client.post(
            url,
            headers=cookie,
            json={"worker_id": person, "is_present": False, "absence_reason": "sick"},
        )
        for person in (cast["ids"]["unseen"][0], 99_999_999)
    ]
    assert [res.status_code for res in said] == [404, 404]
    assert said[0].json() == said[1].json()


async def test_the_cabinets_counters_answer_a_hidden_person_as_nobody(client, cast, auth_cookie):
    foreman, lead = (auth_cookie(cast["people"][name]) for name in ("foreman", "lead"))
    hidden = f"/api/v1/stats/{cast['ids']['unseen'][1]}"

    below = await client.get(hidden, headers=foreman)
    nobody = await client.get("/api/v1/stats/немає-такого", headers=foreman)
    assert (below.status_code, below.json()) == (nobody.status_code, nobody.json())
    assert below.status_code == 404
    assert (await client.get(hidden, headers=lead)).status_code == 200


async def test_the_person_card_names_a_hidden_foreman_as_hidden(client, cast, auth_cookie):
    url = f"/api/v1/people/{cast['ids']['seen'][0]}/profile"
    below = await read(client, auth_cookie(cast["people"]["foreman"]), url)
    assert below["person"]["foreman"]["full_name"] == HIDDEN
    own = await read(client, auth_cookie(cast["people"]["seen"]), "/api/v1/people/me/profile")
    assert own["person"]["foreman"]["full_name"] == HIDDEN


async def test_a_pay_day_names_a_hidden_marker_as_hidden_and_still_pays_everybody(
    client, make_worker, cast, auth_cookie
):
    """Pay keeps its own gate: the hidden person's days stay payable, the marker is masked."""
    officer = await make_worker("hr", full_name="Кадровик Ольга")
    cookie = auth_cookie(officer)
    month = {"month": today_kyiv().replace(day=1).isoformat()}
    seen, unseen = cast["ids"]["seen"][0], cast["ids"]["unseen"][0]

    grid = (await read(client, cookie, "/api/v1/director/payments", **month))["data"]
    rows = {row["worker_id"]: row for row in grid["people"]}
    assert {seen, unseen} <= set(rows)
    assert rows[seen]["cells"][today_kyiv().isoformat()]["marked_by"] == HIDDEN

    card = await read(client, cookie, f"/api/v1/director/payments/worker/{seen}", **month)
    assert {day["marked_by"] for day in card["data"]["days"] if day.get("marked_by")} == {HIDDEN}

    above = await read(
        client, auth_cookie(cast["people"]["boss"]), "/api/v1/director/payments", **month
    )
    names = {row["worker_id"]: row for row in above["data"]["people"]}
    assert names[seen]["cells"][today_kyiv().isoformat()]["marked_by"] == "Начальник Тихий"


async def test_ones_own_pay_tab_names_a_hidden_marker_as_hidden(client, cast, auth_cookie):
    data = await read(client, auth_cookie(cast["people"]["seen"]), "/api/v1/auth/profile/pay")
    assert HIDDEN in str(data)
    assert "Начальник Тихий" not in str(data)


async def test_an_author_is_masked_whole_and_never_inside_a_longer_name():
    mask = StealthMask(ids=frozenset({7}), names=("Іван Петренко",))
    assert mask.author("Іван Петренко") == HIDDEN
    assert mask.author("Іван Петренкович") == "Іван Петренкович"
    assert mask.author("Хто завгодно", 7) == HIDDEN
    assert mask.author(None) is None
    data = {"marked_by": "Іван Петренко", "note": "Іван Петренко", "in": [{"marked_by": None}]}
    assert mask_authors(data, mask, frozenset({"marked_by"})) == {
        "marked_by": HIDDEN,
        "note": "Іван Петренко",
        "in": [{"marked_by": None}],
    }
