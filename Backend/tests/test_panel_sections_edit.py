"""The list of control-panel sections a bundle opens, edited («Р-16», 24.09.2026).

`roles.control_panel_sections` narrows the panel: null is «every section the
rights allow», a list names the sections and no others. The two screens that
edit a bundle -- «Системні ролі» and «Права посади» -- write it, the session
ships it, and the dossier names it. Three shapes are refused: an empty list
(keeping a bundle out of the panel is the panel right's job), an id that names
no section, and a list on a bundle of rank 5 or above, which sees everything
its rights open by the owner's rule.
"""

import re
import uuid
from pathlib import Path

import pytest

from core.role_registry import BUILTIN_ROLES, PANEL_SECTIONS, SUPERVISOR_RANK

pytestmark = pytest.mark.asyncio

FOREMAN_RIGHTS = [p.value for p in BUILTIN_ROLES["sub_admin"].permissions]
NAV_FILE = (
    Path(__file__).resolve().parents[2]
    / "Frontend"
    / "src"
    / "features"
    / "control-panel"
    / "nav.ts"
)


async def _bundle(client, director, auth_cookie, rank: int = 3) -> str:
    code = f"sections_{uuid.uuid4().hex[:6]}"
    res = await client.post(
        "/api/v1/admin/roles",
        json={
            "code": code,
            "label": "Розділи",
            "rank": rank,
            "permissions": FOREMAN_RIGHTS,
            "long_session": True,
        },
        headers=auth_cookie(director),
    )
    assert res.status_code == 201, res.text
    return code


async def _listed(client, director, auth_cookie, code: str) -> dict:
    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))
    assert res.status_code == 200, res.text
    return next(row for row in res.json()["data"] if row["role"] == code)


async def test_a_list_is_stored_in_nav_order_and_journalled_in_words(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)

    res = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["printers", "main", "printers"]},
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["changed"] is True
    # Not a right: nobody on the bundle is signed out for it.
    assert res.json()["data"]["sessions_ended"] == 0
    assert (await _listed(client, director, auth_cookie, code))["control_panel_sections"] == [
        "main",
        "printers",
    ]
    journal = await client.get("/api/v1/director/action-logs", headers=auth_cookie(director))
    assert any(
        "розділи панелі: усі, які відкривають права → Огляд, Принтери" in row["desc"]
        for row in journal.json()["data"]
    )


async def test_the_session_of_a_wearer_ships_the_new_list(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)
    wearer = await make_worker(code, tg_chat_id="1000000")

    await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main"]},
        headers=auth_cookie(director),
    )
    res = await client.get("/api/v1/foreman/check-session", headers=auth_cookie(wearer))

    assert res.json()["sections"] == ["main"]


async def test_an_absent_field_keeps_the_list_and_a_null_clears_it(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)
    await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main", "audit"]},
        headers=auth_cookie(director),
    )

    kept = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"label": "Розділи ще"},
        headers=auth_cookie(director),
    )
    assert kept.status_code == 200, kept.text
    assert (await _listed(client, director, auth_cookie, code))["control_panel_sections"] == [
        "main",
        "audit",
    ]

    cleared = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": None},
        headers=auth_cookie(director),
    )
    assert cleared.status_code == 200, cleared.text
    assert (await _listed(client, director, auth_cookie, code))["control_panel_sections"] is None


async def test_an_empty_list_is_refused_with_the_panel_right_named(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)

    res = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": []},
        headers=auth_cookie(director),
    )

    assert res.status_code == 422, res.text
    assert "Позначте хоча б один розділ панелі" in res.text
    assert "Відкриває панель керування" in res.text


async def test_an_id_that_names_no_section_is_refused(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)

    res = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main", "reports"]},
        headers=auth_cookie(director),
    )

    assert res.status_code == 422, res.text
    assert "Невідомий розділ панелі: reports" in res.text


async def test_a_bundle_of_rank_five_and_up_is_never_narrowed(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie, rank=SUPERVISOR_RANK)

    res = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main"]},
        headers=auth_cookie(director),
    )

    assert res.status_code == 422, res.text
    assert "бачить усі розділи" in res.text


async def test_a_narrowed_bundle_cannot_be_walked_up_to_five_with_its_list(
    client, make_worker, auth_cookie
):
    """The end state is what is asked, like the maintenance key: a rank-4 list
    walked to 5 is the same row as a rank-5 list typed in."""
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie, rank=4)
    await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main"]},
        headers=auth_cookie(director),
    )

    walked = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"rank": SUPERVISOR_RANK},
        headers=auth_cookie(director),
    )
    assert walked.status_code == 422, walked.text

    both = await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"rank": SUPERVISOR_RANK, "control_panel_sections": None},
        headers=auth_cookie(director),
    )
    assert both.status_code == 200, both.text


async def test_a_posts_rights_screen_reads_and_writes_the_list(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": f"Розмітник {uuid.uuid4().hex[:4]}"},
        headers=auth_cookie(director),
    )
    assert created.status_code == 201, created.text
    spec_id = created.json()["data"]["id"]

    before = await client.get(
        f"/api/v1/admin/specializations/{spec_id}/permissions", headers=auth_cookie(director)
    )
    assert before.json()["data"]["control_panel_sections"] is None

    res = await client.put(
        f"/api/v1/admin/specializations/{spec_id}/permissions",
        json={"control_panel_sections": ["printers"]},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text

    after = await client.get(
        f"/api/v1/admin/specializations/{spec_id}/permissions", headers=auth_cookie(director)
    )
    assert after.json()["data"]["control_panel_sections"] == ["printers"]


async def test_the_dossier_names_the_persons_bundle_list(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    code = await _bundle(client, director, auth_cookie)
    await client.put(
        f"/api/v1/admin/roles/{code}",
        json={"control_panel_sections": ["main", "printers"]},
        headers=auth_cookie(director),
    )
    person = await make_worker(code)
    plain = await make_worker("worker")

    narrowed = await client.get(
        f"/api/v1/admin/worker/{person.id}/permissions", headers=auth_cookie(director)
    )
    untouched = await client.get(
        f"/api/v1/admin/worker/{plain.id}/permissions", headers=auth_cookie(director)
    )

    assert narrowed.json()["data"]["panel_sections"] == ["main", "printers"]
    assert untouched.json()["data"]["panel_sections"] is None


@pytest.mark.skipif(not NAV_FILE.exists(), reason="the checkout carries no frontend here")
async def test_the_section_list_agrees_with_the_panels_own_nav():
    """Two copies of one list, one per stack: the server refuses and journals
    by this one, the panel draws by nav.ts. A section added to one and not the
    other is either unreachable or unspellable."""
    source = NAV_FILE.read_text(encoding="utf-8")
    nav = re.findall(r"\{\s*id:\s*'([a-z_]+)',\s*label:\s*'([^']+)'", source)

    assert nav == list(PANEL_SECTIONS.items())
