"""The floor on the wire: whoever built the answer, a hidden doer is not named («Ж-15c», G7).

The routes here are the tests' own, added to the real application, so that every
answer passes the real hook and the real `get_current_user`: what is proved is
the hook, and which services forget their masks does not matter to it.
"""

import json

import pytest
from fastapi import Depends
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import update

from core import stealth_floor
from core.errors import ConflictError
from core.security import get_current_user
from core.stealth import HIDDEN_NAME, NAMED_PAY_PATHS, names_the_paid
from core.stealth_floor import FloorMask, mask_body
from database.models import Worker
from main import app

HIDDEN = "Вітренко Лідія О'Нілівна"
SEEN = "/api/v1/test-floor/seen"
KIOSK = "/api/v1/test-floor/kiosk"
REFUSED = "/api/v1/test-floor/refused"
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
    client, make_worker, auth_cookie, routes, hidden, monkeypatch, db
):
    """The list is kept for seconds, and the write that changes it drops it."""
    monkeypatch.setattr(stealth_floor, "KEPT_FOR", 600.0)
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
