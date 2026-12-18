"""«Ж-4d»: the two doors of the smart registration, on the pretend internet.

`test_urlfetch.py` proves the guard; this proves who may use it and what he is
told. The rights first — MANAGE_WAREHOUSE, so a foreman is refused and the
storekeeper served — then the shared bucket of thirty calls in ten minutes,
then one Ukrainian sentence per refusal, and the photo stored the way an
upload stores it.

The network guard here is narrower than the unit file's: the database and
Redis are real sockets these tests need, so only the `socket` that
`core.urlfetch` sees is replaced — by a namespace that refuses everything —
and the pretend internet is installed on that namespace.
"""

from __future__ import annotations

import json
import logging
import types
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from urlfetch_fakes import FakeWeb, image_bytes, page, redirect, refuse_network, response

from core import urlfetch
from core.redis_client import redis_client
from database.models import CatalogMedia, Material

pytestmark = pytest.mark.db

FETCH = "/api/v1/director/materials/fetch-info"
FIXTURES = Path(__file__).parent / "fixtures" / "urlfetch"


def photo_door(material_id: int) -> str:
    return f"/api/v1/director/materials/{material_id}/photo-from-url"


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """What `core.urlfetch` calls `socket` reaches nothing: a test that forgot
    to install the pretend internet fails instead of fetching."""
    import socket

    monkeypatch.setattr(
        urlfetch,
        "socket",
        types.SimpleNamespace(
            AF_INET=socket.AF_INET,
            AF_INET6=socket.AF_INET6,
            SOCK_STREAM=socket.SOCK_STREAM,
            getaddrinfo=refuse_network,
            create_connection=refuse_network,
        ),
    )


@pytest.fixture
def web(monkeypatch) -> FakeWeb:
    fake = FakeWeb(monkeypatch, urlfetch.socket)
    monkeypatch.setattr(urlfetch, "_wrap_tls", fake.wrap_tls)
    return fake


@pytest.fixture(autouse=True)
async def a_full_bucket():
    """Every test from here shares one address, and so one bucket: each starts
    with thirty calls and leaves none spent for the rest of the suite."""

    async def empty() -> None:
        async for key in redis_client.scan_iter("rl:urlfetch:*"):
            await redis_client.delete(key)

    await empty()
    yield
    await empty()


@pytest.fixture
async def keeper(make_worker):
    """MANAGE_WAREHOUSE lives in the shift lead's bundle (and the director's)."""
    return await make_worker("shift_lead", full_name=f"Комірник {uuid.uuid4().hex[:4]}")


async def a_material(db) -> Material:
    material = Material(
        name=f"Нікелева стрічка {uuid.uuid4().hex[:6]}", unit="кг", current_stock=Decimal("0")
    )
    db.add(material)
    await db.flush()
    return material


def a_product_page(web: FakeWeb, *, photo: bytes | None = None) -> str:
    """The shop's page from the fixture, with its photo where og:image points."""
    html = (FIXTURES / "og_tags.html").read_text(encoding="utf-8")
    web.host("shop.example")
    web.serve("shop.example", "/p/nickel", page(html))
    if photo is not None:
        web.serve(
            "shop.example",
            "/media/catalog/nickel-0-15x8.jpg",
            response(200, photo, content_type="image/jpeg"),
        )
    return "https://shop.example/p/nickel"


# --- who may ---------------------------------------------------------------


async def test_a_foreman_is_refused_both_doors_before_anything_is_fetched(
    client, db, auth_cookie, make_worker, web
):
    foreman = await make_worker("sub_admin")
    material = await a_material(db)
    headers = auth_cookie(foreman)

    for door in (FETCH, photo_door(material.id)):
        answer = await client.post(door, json={"url": "https://shop.example/p"}, headers=headers)
        assert answer.status_code == 403, door
    assert web.lookups == [], "a refused right costs no lookup"


async def test_the_storekeeper_gets_the_name_the_description_and_a_preview(
    client, auth_cookie, keeper, web
):
    url = a_product_page(web, photo=image_bytes("JPEG"))

    answer = await client.post(FETCH, json={"url": url}, headers=auth_cookie(keeper))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["title"] == "Нікелева стрічка 0,15×8 мм, 1 кг"
    assert data["description"].startswith("Чистий нікель 99,6 %")
    assert data["image_url"] == "https://shop.example/media/catalog/nickel-0-15x8.jpg"
    assert data["image_preview"].startswith("data:image/webp;base64,")
    assert data["image_note"] == ""
    assert data["source"] == "shop.example"
    text = json.dumps(answer.json(), ensure_ascii=False)
    assert "1450" not in text and "1 450" not in text, "a price is never read off the page"


async def test_a_photo_that_does_not_decode_never_fails_the_page(client, auth_cookie, keeper, web):
    url = a_product_page(web, photo=image_bytes("GIF"))

    answer = await client.post(FETCH, json={"url": url}, headers=auth_cookie(keeper))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["title"] == "Нікелева стрічка 0,15×8 мм, 1 кг"
    assert data["image_url"] == "" and data["image_preview"] == ""
    assert data["image_note"].startswith("Фото з сайту не підійшло")
    assert "вручну" in data["image_note"]


async def test_the_bucket_is_thirty_calls_and_a_refused_right_spends_none_of_it(
    client, auth_cookie, keeper, make_worker, web
):
    foreman = await make_worker("sub_admin")
    for _ in range(5):
        assert (
            await client.post(FETCH, json={"url": "x"}, headers=auth_cookie(foreman))
        ).status_code == 403

    headers = auth_cookie(keeper)
    answers = [
        (
            await client.post(FETCH, json={"url": "ftp://shop.example/p"}, headers=headers)
        ).status_code
        for _ in range(30)
    ]
    assert answers == [422] * 30

    last = await client.post(FETCH, json={"url": "ftp://shop.example/p"}, headers=headers)
    assert last.status_code == 429
    # «СК-51»: the house sentence names its wait, the same seconds as Retry-After.
    wait = last.headers["Retry-After"]
    assert last.json()["detail"] == (
        f"Забагато запитів із цього пристрою. Спробуйте знову через {wait} с."
    )

    # One bucket for both doors: a material with its photo is two calls.
    other = await client.post(
        photo_door(1), json={"url": "https://shop.example/a.jpg"}, headers=headers
    )
    assert other.status_code == 429


# --- what he is told ---------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["shop.example/p", "ftp://shop.example/p", "javascript:alert(1)", "https://"],
)
async def test_a_link_that_is_not_a_web_address(client, auth_cookie, keeper, web, url):
    answer = await client.post(FETCH, json={"url": url}, headers=auth_cookie(keeper))

    assert answer.status_code == 422
    assert answer.json()["detail"] == "Посилання має починатися з http:// або https://"
    assert web.lookups == []


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8000/api/v1/health",
        "http://router.plant/",
    ],
)
async def test_an_inside_address_is_one_sentence_whatever_the_reason(
    client, auth_cookie, keeper, web, url
):
    web.host("router.plant", "192.168.0.1")

    answer = await client.post(FETCH, json={"url": url}, headers=auth_cookie(keeper))

    assert answer.status_code == 422
    assert answer.json()["detail"] == "Адресу не вдалося відкрити - перевірте посилання"
    assert web.connects == []


async def test_a_name_that_does_not_resolve_and_an_inside_address_are_one_answer(
    client, db, auth_cookie, keeper, web, caplog
):
    """Security amendment to «Ж-4d»: the two must not be told apart, or a
    storekeeper's link maps which of our network's names exist. Byte for
    byte, on both doors; the real reason is in the log at warning level."""
    material = await a_material(db)
    headers = auth_cookie(keeper)
    web.host("inside.example", "10.0.0.1")

    with caplog.at_level(logging.WARNING, logger="prometheya"):
        answers = {
            (door, name): await client.post(
                door, json={"url": f"https://{name}/a.jpg"}, headers=headers
            )
            for door in (FETCH, photo_door(material.id))
            for name in ("inside.example", "nowhere.example")
        }

    for door in (FETCH, photo_door(material.id)):
        inside = answers[(door, "inside.example")]
        nowhere = answers[(door, "nowhere.example")]
        assert inside.status_code == nowhere.status_code == 422, door
        assert inside.content == nowhere.content, door
        assert inside.json() == {"detail": "Адресу не вдалося відкрити - перевірте посилання"}
        for leak in ("10.0.0.1", "inside.example", "nowhere.example", "lookup"):
            assert leak not in inside.text and leak not in nowhere.text
    assert web.connects == []

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("RefusedError" in m and "inside.example -> 10.0.0.1" in m for m in warnings)
    assert any("LookupFailedError" in m and "lookup nowhere.example" in m for m in warnings)


async def test_a_redirect_inside_is_the_same_sentence(client, auth_cookie, keeper, web):
    web.host("shop.example")
    web.serve("shop.example", "/p", redirect("http://169.254.169.254/latest/meta-data/"))

    answer = await client.post(
        FETCH, json={"url": "http://shop.example/p"}, headers=auth_cookie(keeper)
    )

    assert answer.status_code == 422
    assert answer.json()["detail"] == "Адресу не вдалося відкрити - перевірте посилання"
    assert web.connects == [("93.184.216.34", 80)], "only the shop itself was reached"


async def test_a_silent_site(client, auth_cookie, keeper, web):
    web.host("shop.example")
    web.serve("shop.example", "/p", TimeoutError("the server says nothing"))

    answer = await client.post(
        FETCH, json={"url": "http://shop.example/p"}, headers=auth_cookie(keeper)
    )

    assert answer.status_code == 504
    assert answer.json()["detail"] == (
        "Сайт не відповів за 10 секунд - спробуйте пізніше або заповніть картку вручну"
    )


async def test_a_page_over_a_megabyte(client, auth_cookie, keeper, web):
    web.host("shop.example")
    # The head says a hundred bytes; the server keeps sending past a megabyte.
    head = response(200, content_type="text/html", headers={"Content-Length": "100"}, length=False)
    piece = b"<p>" + b"x" * (64 * 1024 - 3)
    web.serve("shop.example", "/p", head, *([piece] * 20))

    answer = await client.post(
        FETCH, json={"url": "http://shop.example/p"}, headers=auth_cookie(keeper)
    )

    assert answer.status_code == 413
    assert answer.json()["detail"] == "Сторінка завелика (понад 1 МБ)"


async def test_a_link_to_a_file_rather_than_a_page(client, auth_cookie, keeper, web):
    web.host("shop.example")
    web.serve(
        "shop.example", "/catalog.pdf", response(200, b"%PDF-1.7", content_type="application/pdf")
    )

    answer = await client.post(
        FETCH, json={"url": "http://shop.example/catalog.pdf"}, headers=auth_cookie(keeper)
    )

    assert answer.status_code == 415
    assert answer.json()["detail"] == "За посиланням не сторінка сайту"


async def test_a_site_that_answers_an_error(client, auth_cookie, keeper, web):
    web.host("shop.example")
    web.serve("shop.example", "/p", response(503, b"busy"))

    answer = await client.post(
        FETCH, json={"url": "http://shop.example/p"}, headers=auth_cookie(keeper)
    )

    assert answer.status_code == 502
    assert answer.json()["detail"] == (
        "Сайт відповів помилкою 503 - спробуйте пізніше або заповніть картку вручну"
    )


# --- the photo ---------------------------------------------------------------


async def test_the_kept_photo_is_stored_like_an_upload(client, db, auth_cookie, keeper, web):
    material = await a_material(db)
    web.host("shop.example")
    web.serve(
        "shop.example",
        "/media/nickel.png",
        response(200, image_bytes("PNG"), content_type="image/png"),
    )

    answer = await client.post(
        photo_door(material.id),
        json={"url": "https://shop.example/media/nickel.png"},
        headers=auth_cookie(keeper),
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["kind"] == "photo"
    assert data["byte_size"] > 0
    row = await db.scalar(select(CatalogMedia).where(CatalogMedia.material_id == material.id))
    assert row is not None and row.kind == "photo"
    assert row.uploaded_by_name == keeper.full_name


async def test_a_gif_is_refused_with_the_uploads_own_sentence(client, db, auth_cookie, keeper, web):
    material = await a_material(db)
    web.host("shop.example")
    web.serve("shop.example", "/a.gif", response(200, image_bytes("GIF"), content_type="image/gif"))

    answer = await client.post(
        photo_door(material.id),
        json={"url": "https://shop.example/a.gif"},
        headers=auth_cookie(keeper),
    )

    assert answer.status_code == 422
    assert "JPEG, PNG або WebP" in answer.json()["detail"]
    assert (
        await db.scalar(select(CatalogMedia).where(CatalogMedia.material_id == material.id)) is None
    )


async def test_a_page_where_a_photo_was_expected(client, db, auth_cookie, keeper, web):
    material = await a_material(db)
    web.host("shop.example")
    web.serve("shop.example", "/p", page("<title>Товар</title>"))

    answer = await client.post(
        photo_door(material.id),
        json={"url": "https://shop.example/p"},
        headers=auth_cookie(keeper),
    )

    assert answer.status_code == 415
    assert answer.json()["detail"] == "За посиланням не зображення"


async def test_an_unknown_material_costs_no_fetch(client, auth_cookie, keeper, web):
    web.host("shop.example")

    answer = await client.post(
        photo_door(2_000_000_000),
        json={"url": "https://shop.example/a.jpg"},
        headers=auth_cookie(keeper),
    )

    assert answer.status_code == 404
    assert answer.json()["detail"] == "Матеріал не знайдено"
    assert web.lookups == []


async def test_the_form_s_two_calls_create_then_photo_on_the_new_id(
    client, auth_cookie, keeper, web
):
    """What the create form does when the box is ticked: the material first,
    then the photo on the id the create answered."""
    headers = auth_cookie(keeper)
    web.host("shop.example")
    web.serve(
        "shop.example",
        "/media/nickel.webp",
        response(200, image_bytes("WEBP"), content_type="image/webp"),
    )

    created = await client.post(
        "/api/v1/director/materials",
        json={"name": f"Нікель {uuid.uuid4().hex[:6]}", "unit": "кг", "initial_stock": 0},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    material_id = created.json()["data"]["id"]

    answer = await client.post(
        photo_door(material_id),
        json={"url": "https://shop.example/media/nickel.webp"},
        headers=headers,
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["kind"] == "photo"
    assert web.tls == ["shop.example"], "SNI carries the name"
