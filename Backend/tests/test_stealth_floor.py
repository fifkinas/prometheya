"""The floor on the wire: whoever built the answer, a hidden doer is not named («Ж-15c», G7).

The routes here are the tests' own, added to the real application, so that every
answer passes the real hook and the real `get_current_user`: what is proved is
the hook, and which services forget their masks does not matter to it.
"""

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pytest
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

import main
from core import stealth_floor
from core.errors import ConflictError
from core.security import RequestReader, get_current_user
from core.stealth import HIDDEN_NAME, NAMED_PAY_PATHS, StealthMask, names_the_paid
from core.stealth_floor import FloorMask, mask_body
from database.config import get_db
from database.models import Worker
from main import app

HIDDEN = "Вітренко Лідія О'Нілівна"
SEEN = "/api/v1/test-floor/seen"
KIOSK = "/api/v1/test-floor/kiosk"
REFUSED = "/api/v1/test-floor/refused"
REFUSED_WITH = "/api/v1/test-floor/refused-with"
LISTED = "/api/v1/test-floor/listed"
PLAIN = "/api/v1/test-floor/plain"
SIGN_IN = "/api/v1/test-floor/sign-in"
PAY = "/api/v1/director/payments/test-floor"


def answer(name: str = HIDDEN) -> dict:
    """One of everything the floor has to tell apart."""
    return {
        "rows": [{"printed_by_name": name, "paid_by": name, "foreman": name, "note": name}],
        "full_name": name,
        "created_by": "Коваль Остап",
        "price": 1e-07,
        "total": 1.0,
    }


@pytest.fixture
def routes():
    """The tests' routes on the application, and off it again."""
    kept = list(app.router.routes)

    @app.get(SEEN)
    async def seen(reader: Worker = Depends(get_current_user)):
        return JSONResponse({**answer(), "updated_by_name": reader.full_name})

    @app.get(KIOSK)
    async def kiosk():
        return JSONResponse(answer())

    @app.get(REFUSED)
    @app.get(PAY)
    async def refused(reader: Worker = Depends(get_current_user)):
        raise ConflictError(f"Вже змінено: {HIDDEN}.", code="taken")

    @app.get(f"{REFUSED_WITH}/{{status}}")
    async def refused_with(status: int, reader: Worker = Depends(get_current_user)):
        if status == 409:
            raise ConflictError(f"Вже змінено: {HIDDEN}.")
        raise HTTPException(status_code=status, detail="Відмова")

    @app.get(LISTED)
    async def listed(reader: Worker = Depends(get_current_user)):
        return JSONResponse({"detail": [{"msg": HIDDEN}], "voided_by": HIDDEN}, 422)

    @app.get(PLAIN)
    async def plain(reader: Worker = Depends(get_current_user)):
        return PlainTextResponse(f'"paid_by":"{HIDDEN}"')

    @app.get(SIGN_IN)
    async def sign_in():
        reply = JSONResponse({"by": HIDDEN}, headers={"X-Own": "1"})
        reply.set_cookie("one", "1")
        reply.set_cookie("two", "2")
        return reply

    yield
    app.router.routes[:] = kept


@pytest.fixture
def hidden(make_worker):
    async def _make():
        return await make_worker("sub_admin", full_name=HIDDEN, is_hidden=True)

    return _make


# --------------------------------------------------------------------------
# The proof the rest stands on: the hook sees whom the route answered
# --------------------------------------------------------------------------


@pytest.mark.db
async def test_the_hook_knows_the_reader(client, make_worker, auth_cookie, routes, hidden):
    """One route, one hidden doer: rank 5 reads the name, rank 4 reads «приховано»."""
    await hidden()
    lead = await make_worker("shift_lead")
    admin = await make_worker("hr")

    above = await client.get(SEEN, headers=auth_cookie(lead))
    below = await client.get(SEEN, headers=auth_cookie(admin))

    assert above.status_code == below.status_code == 200, (above.text, below.text)
    assert above.json() == {**answer(), "updated_by_name": lead.full_name}
    assert below.json()["rows"] == [
        {
            "printed_by_name": HIDDEN_NAME,
            "paid_by": HIDDEN_NAME,
            "foreman": HIDDEN_NAME,
            # A note is saved back by the page that read it, and a subject is
            # masked where the answer is built.
            "note": HIDDEN,
        }
    ]
    assert below.json()["full_name"] == HIDDEN
    assert below.json()["updated_by_name"] == admin.full_name


@pytest.mark.db
async def test_the_hook_receives_the_record_of_the_reader(
    client, make_worker, auth_cookie, routes, monkeypatch
):
    """If this one test fails, the hook cannot know who reads: stop, the floor has no ground."""
    received = []
    real = main.floor_mask

    async def spy(reader):
        received.append(reader)
        return await real(reader)

    monkeypatch.setattr(main, "floor_mask", spy)
    admin = await make_worker("hr")
    await client.get(SEEN, headers=auth_cookie(admin))

    assert received == [RequestReader(admin.id, admin.full_name, "hr")]


@pytest.mark.db
async def test_in_another_persons_eyes_the_reader_is_that_person(
    client, make_worker, auth_cookie, routes, hidden
):
    """«Дивитися як»: the answer is drawn for the viewed person, and so is the floor (8.15)."""
    await hidden()
    director = await make_worker("super_admin")
    admin = await make_worker("hr")
    own = auth_cookie(director)
    entered = await client.post(f"/api/v1/admin/view-as/{admin.id}", headers=own)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{own['Cookie']}; view_as={entered.cookies['view_as']}"}
    client.cookies.clear()

    viewed = await client.get(SEEN, headers=worn)
    back = await client.get(SEEN, headers=own)

    assert viewed.json()["updated_by_name"] == admin.full_name, "the mode was not on"
    assert viewed.json()["rows"][0]["paid_by"] == HIDDEN_NAME
    assert back.json()["rows"][0]["paid_by"] == HIDDEN


@pytest.mark.db
@pytest.mark.parametrize("status", [403, 404, 409])
async def test_a_refusal_after_the_session_is_gone_is_still_that_refusal(
    client, make_worker, auth_cookie, routes, hidden, db, status
):
    """The real `get_db` rolls back and closes when a route raises, and the reader's
    row is expired and detached by then: the hook must not need it."""
    await hidden()
    lead = auth_cookie(await make_worker("shift_lead"))
    admin = auth_cookie(await make_worker("hr"))

    async def as_in_production():
        async with AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    kept = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = as_in_production
    try:
        above = await client.get(f"{REFUSED_WITH}/{status}", headers=lead)
        below = await client.get(f"{REFUSED_WITH}/{status}", headers=admin)
    finally:
        app.dependency_overrides[get_db] = kept

    assert above.status_code == below.status_code == status, (above.text, below.text)
    named = status == 409
    assert above.json()["detail"] == (f"Вже змінено: {HIDDEN}." if named else "Відмова")
    assert below.json()["detail"] == (f"Вже змінено: {HIDDEN_NAME}." if named else "Відмова")


@pytest.mark.db
async def test_an_answer_nobody_is_known_to_read_masks_them(client, routes, hidden):
    """A table's screen signs nobody in."""
    await hidden()
    read = await client.get(KIOSK)
    assert read.json()["rows"][0]["paid_by"] == HIDDEN_NAME


@pytest.mark.db
async def test_the_readers_own_name_stays_and_a_namesake_does_not(
    client, make_worker, auth_cookie, routes, hidden
):
    """A hidden foreman reads her own acts; the name is masked for the man at the next table."""
    herself = await hidden()
    other = await make_worker("sub_admin")
    # A visible person with the very same name: the text cannot tell them apart.
    await make_worker("worker", full_name=HIDDEN)

    own = await client.get(SEEN, headers=auth_cookie(herself))
    his = await client.get(SEEN, headers=auth_cookie(other))

    assert own.json() == {**answer(), "updated_by_name": HIDDEN}
    assert his.json()["rows"][0]["printed_by_name"] == HIDDEN_NAME


@pytest.mark.db
async def test_a_refusal_loses_the_name_except_where_pay_names_the_person(
    client, make_worker, auth_cookie, routes, hidden
):
    await hidden()
    cookie = auth_cookie(await make_worker("hr"))

    ordinary = await client.get(REFUSED, headers=cookie)
    pay = await client.get(PAY, headers=cookie)
    listed = await client.get(LISTED, headers=cookie)

    assert ordinary.status_code == 409
    assert ordinary.json() == {"detail": f"Вже змінено: {HIDDEN_NAME}.", "code": "taken"}
    assert pay.json()["detail"] == f"Вже змінено: {HIDDEN}."
    assert listed.status_code == 422
    assert listed.json() == {"detail": [{"msg": HIDDEN}], "voided_by": HIDDEN_NAME}


@pytest.mark.db
async def test_the_headers_survive_and_another_body_is_not_read(
    client, make_worker, auth_cookie, routes, hidden
):
    await hidden()
    signed = await client.get(SIGN_IN)
    plain = await client.get(PLAIN, headers=auth_cookie(await make_worker("hr")))

    assert signed.json() == {"by": HIDDEN_NAME}
    assert [line.split(";")[0] for line in signed.headers.get_list("set-cookie")] == [
        "one=1",
        "two=2",
    ]
    assert signed.headers["x-own"] == "1"
    assert signed.headers["content-length"] == str(len(signed.content))
    assert signed.headers["x-request-id"]
    assert plain.text == f'"paid_by":"{HIDDEN}"'


@pytest.mark.db
async def test_a_person_shown_a_moment_ago_is_named_at_once(
    client, make_worker, auth_cookie, routes, hidden, db
):
    """The list is kept for seconds, and the write that changes it drops it."""
    # Set by hand: `client` puts the real value back, and monkeypatch, undone
    # after it, would put back the zero `client` had lent.
    stealth_floor.KEPT_FOR = 600.0
    her = await hidden()
    chief = await make_worker("super_admin")
    cookie = auth_cookie(await make_worker("hr"))
    assert (await client.get(SEEN, headers=cookie)).json()["rows"][0]["paid_by"] == HIDDEN_NAME

    # Behind the application's back: the kept list still answers.
    await db.execute(update(Worker).where(Worker.id == her.id).values(is_hidden=False))
    assert (await client.get(SEEN, headers=cookie)).json()["rows"][0]["paid_by"] == HIDDEN_NAME
    await db.execute(update(Worker).where(Worker.id == her.id).values(is_hidden=True))

    shown = await client.put(
        f"/api/v1/admin/worker/{her.id}/specialization",
        headers=auth_cookie(chief),
        json={"specialization": her.specialization, "is_hidden": False},
    )
    assert shown.status_code == 200, shown.text
    assert (await client.get(SEEN, headers=cookie)).json()["rows"][0]["paid_by"] == HIDDEN


@pytest.mark.db
async def test_a_list_that_cannot_be_read_names_no_doer(
    client, make_worker, auth_cookie, routes, hidden, monkeypatch
):
    """Unknown is not «nobody»: every doer is masked, and the answer is still an answer."""
    await hidden()
    admin = await make_worker("hr")

    def refuses():
        raise ConnectionError("no database")

    monkeypatch.setattr(stealth_floor, "open_session", refuses)
    read = await client.get(SEEN, headers=auth_cookie(admin))

    assert read.status_code == 200
    assert read.json()["created_by"] == HIDDEN_NAME
    assert read.json()["rows"][0]["paid_by"] == HIDDEN_NAME
    assert read.json()["updated_by_name"] == admin.full_name


def test_an_unread_list_leaves_no_full_name_in_a_refusal():
    """Nobody knows who is hidden, so a full name goes and the reason stays."""
    unsure = FloorMask((), own="Марія Шевченко", certain=False)
    body = json.dumps({"detail": "Стіл зайнятий: Іван Нечуй-Левицький. Пересадіть людину"}).encode()
    said = json.loads(mask_body(body, unsure, status=409, path=SEEN))["detail"]
    assert said == f"Стіл зайнятий: {HIDDEN_NAME}. Пересадіть людину"

    own = json.dumps({"detail": "Стіл тримає Марія Шевченко"}).encode()
    assert mask_body(own, unsure, status=409, path=SEEN) == own
    paid = "/api/v1/director/payments/worker/7"
    assert mask_body(body, unsure, status=409, path=paid) == body
    assert mask_body(body, unsure, status=200, path=SEEN) == body


# --------------------------------------------------------------------------
# The bytes
# --------------------------------------------------------------------------


MASK = FloorMask((HIDDEN,))


@pytest.mark.parametrize("escaped", [False, True])
def test_everything_but_the_masked_values_is_the_routes_own_bytes(escaped):
    """Not parsed and written again: 1e-07 and 1.0 stay as the route wrote them."""
    body = json.dumps(answer(), ensure_ascii=escaped, separators=(",", ":")).encode()
    masked = mask_body(body, MASK, status=200, path=SEEN)

    assert masked != body
    name = json.dumps(HIDDEN, ensure_ascii=escaped).encode()
    word = json.dumps(HIDDEN_NAME, ensure_ascii=False).encode()
    assert masked.count(word) == 3
    assert masked.replace(word, name) == body


def test_words_that_only_look_like_a_field_are_not_one():
    """A key quoted inside a note, a longer name, a name under another key."""
    data = {
        "note": f'{{"paid_by":"{HIDDEN}"}}',
        "paid_by": f"{HIDDEN} мол.",
        "paid_by_whom": HIDDEN,
        "by": [HIDDEN],
    }
    body = json.dumps(data, ensure_ascii=False).encode()
    assert mask_body(body, MASK, status=200, path=SEEN) == body


def test_only_the_refusals_own_sentence_is_rewritten():
    """A `detail` that lies among the refusal's facts is data."""
    body = json.dumps(
        {"extra": {"detail": HIDDEN}, "detail": f"{HIDDEN} тут"}, ensure_ascii=False
    ).encode()
    read = json.loads(mask_body(body, MASK, status=409, path=SEEN))
    assert read == {"extra": {"detail": HIDDEN}, "detail": f"{HIDDEN_NAME} тут"}


def test_the_pay_paths_are_whole_segments():
    for path in NAMED_PAY_PATHS:
        assert names_the_paid(path), path
        assert names_the_paid(f"{path}/7"), path
        assert not names_the_paid(f"{path}-old"), path
    assert names_the_paid("/api/v1/admin/worker/7/pay-rate")
    assert not names_the_paid("/api/v1/admin/worker/7/contacts")


# --------------------------------------------------------------------------
# One list for everybody, read before the route
# --------------------------------------------------------------------------


@pytest.fixture
def base(monkeypatch):
    """A database that only counts: how often the list was read, and what it holds."""
    seen = SimpleNamespace(reads=0, hang=False, people=[SimpleNamespace(id=1, full_name=HIDDEN)])

    async def execute(_):
        seen.reads += 1
        await asyncio.sleep(60 if seen.hang else 0)
        return SimpleNamespace(all=lambda: seen.people)

    @contextlib.asynccontextmanager
    async def session():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(stealth_floor, "open_session", session)
    monkeypatch.setattr(stealth_floor, "READ_WITHIN", 0.05)
    stealth_floor.forget_hidden()
    yield seen
    stealth_floor.forget_hidden()


async def through_the_hook(path: str, route=None) -> bytes:
    """One request through the hook alone, with nobody signed in."""

    async def answered(_):
        if route is not None:
            route()
        return StreamingResponse(iter([json.dumps({"by": HIDDEN})]), media_type="application/json")

    request = Request({"type": "http", "method": "GET", "path": path, "headers": []})
    response = await main.mask_hidden_doers(request, answered)
    if isinstance(response, StreamingResponse):
        return "".join([part async for part in response.body_iterator]).encode()
    return bytes(response.body)


async def test_a_crowd_reads_the_list_once(base):
    """Forty answers at once each asking for a connection of their own is a pool that stops."""
    answers = await asyncio.gather(*(through_the_hook(SEEN) for _ in range(40)))
    assert base.reads == 1
    assert {json.loads(body)["by"] for body in answers} == {HIDDEN_NAME}


async def test_the_list_is_read_while_the_request_holds_no_connection(base):
    """Before the route, so before its session: the route finds the list already read."""
    found = []
    await through_the_hook(SEEN, route=lambda: found.append(base.reads))
    assert found == [1]
    assert base.reads == 1


async def test_a_person_hidden_by_the_route_itself_is_masked_in_its_answer(base):
    base.people = []

    def hides():
        base.people = [SimpleNamespace(id=1, full_name=HIDDEN)]
        stealth_floor.forget_hidden()

    assert json.loads(await through_the_hook(SEEN, route=hides))["by"] == HIDDEN_NAME
    assert base.reads == 2


async def test_a_database_that_hangs_holds_nobody_for_long(base):
    base.hang = True
    started = asyncio.get_running_loop().time()
    bodies = await asyncio.gather(*(through_the_hook(SEEN) for _ in range(10)))

    assert asyncio.get_running_loop().time() - started < 1
    assert base.reads == 1
    assert {json.loads(body)["by"] for body in bodies} == {HIDDEN_NAME}


@pytest.mark.parametrize("probe", ["/", "/health"])
async def test_a_probe_does_not_ask_who_is_hidden(base, probe):
    base.hang = True
    await through_the_hook(probe)
    assert base.reads == 0


# --------------------------------------------------------------------------
# What a name is
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("Стіл тримає 'Іван'", f"Стіл тримає '{HIDDEN_NAME}'"),
        ("Вже зроблено (Іван, 12.12)", f"Вже зроблено ({HIDDEN_NAME}, 12.12)"),
        ("За столом тепер Іван.", f"За столом тепер {HIDDEN_NAME}."),
        ("Стіл: Іван", f"Стіл: {HIDDEN_NAME}"),
        ("Іван - зварник", f"{HIDDEN_NAME} - зварник"),
        ("Майстер «Іван»", f"Майстер «{HIDDEN_NAME}»"),
        ("Іван Петренко вже є", f"{HIDDEN_NAME} вже є"),
        ("Зроблено Івановим столом", None),
        ("Мар'яна вже тут", None),
        ("Мар’яна вже тут", None),
        ("Місто Іван-Франківськ", None),
        ("Стіл 5Іван", None),
        ("іван та інші", None),
    ],
)
def test_a_hidden_name_is_cut_as_a_whole_word(said, read):
    mask = StealthMask(names=("Іван Петренко", "Іван", "Мар"))
    assert mask.scrub(said) == (read or said)


def refusal(said: str, mask: FloorMask) -> str:
    body = json.dumps({"detail": said}, ensure_ascii=False).encode()
    return json.loads(mask_body(body, mask, status=409, path=SEEN))["detail"]


@pytest.mark.parametrize("certain", [True, False])
def test_the_readers_own_name_is_whole_beside_a_hidden_one(certain):
    """A hidden card «Іван» must not cut the reader's own «Іван Петренко»."""
    mask = FloorMask(("Іван",), own="Іван Петренко", certain=certain)
    assert refusal("Стіл тримає Іван Петренко", mask) == "Стіл тримає Іван Петренко"
    assert refusal("Іван. Далі Іван Петренко", mask) == f"{HIDDEN_NAME}. Далі Іван Петренко"


def test_an_unread_list_still_knows_the_names_it_read_last():
    assert refusal("Стіл тримає Іван.", FloorMask(("Іван",), certain=False)) == (
        f"Стіл тримає {HIDDEN_NAME}."
    )
    own = FloorMask((), own="Марія Шевченко", certain=False)
    assert refusal("Працівник Марія Шевченко вже в архіві", own).endswith(
        "Марія Шевченко вже в архіві"
    )


def test_an_unread_list_does_not_make_a_person_of_a_code():
    data = {"actor": "person", "by": "", "admin": "auto:17_40", "author": "Коваль Остап"}
    body = json.dumps(data, ensure_ascii=False).encode()
    read = json.loads(mask_body(body, FloorMask(certain=False), status=200, path=SEEN))
    assert read == {**data, "author": HIDDEN_NAME}


def test_a_long_refusal_is_read_once():
    """Every step back inside a word would make this take minutes."""
    said = "А" * 40_000
    assert refusal(said, FloorMask(certain=False)) == said
