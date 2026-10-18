"""«Нововведення» and the site's version («Ю», 17.10.2026).

What is pinned here:

* the file `data/changes.json` -- every entry has the five fields, a kind and a
  section from the vocabulary, a time with its offset that is not ahead of the
  clock, a sentence of at most 400 characters, and the file runs oldest to
  newest; the backfill of «Р-24»'s list is all there;
* `GET /api/v1/changes` -- the version, the list newest first, the vocabulary
  and the person's own «Прочитано»; the panel's door, not a rank;
* «Прочитано» at its new path and at the old one a bundle from before «Ю» calls;
* the workbook -- the title rows, the sheet, the columns, the filters, the
  rank-6 door, the refusals, and a sentence beginning with `=` kept as text;
* the release line in the journal, once per version, never on a local build,
  and kept for all time;
* the version string a deploy run gets (`scripts/release_version.sh`) and the
  completeness warning's rule (`scripts/check_changes_entry.py`).
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.routers.changes import BAD_DAY, BAD_KIND, BAD_PERIOD, EXPORT_REFUSAL
from core.role_registry import PANEL_SECTIONS
from core.timeutils import now_kyiv
from database.models import AdminActionLog
from services import changes, changes_export

LIST = "/api/v1/changes"
SEEN = "/api/v1/changes/seen"
LEGACY_SEEN = "/api/v1/auth/changes-seen"
EXPORT = "/api/v1/director/changes/export.xlsx"
SESSION = "/api/v1/foreman/check-session"

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """«Прочитано» goes through the rate limiter; see test_ui_settings.py."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def no_release_env(monkeypatch):
    """A test machine is a local build unless a test says otherwise."""
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("APP_BUILT_AT", raising=False)


def raw_file() -> list[dict]:
    return json.loads(changes.DATA_FILE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


def test_the_file_parses_and_keeps_every_backfilled_entry():
    entries = changes.entries()
    # 71 from «Р-24»'s list plus «Ю»'s own; only ever more.
    assert len(entries) >= 72
    assert {e.by for e in entries} == {"Стас, програміст"}


def test_every_entry_uses_the_vocabulary_and_fits_one_sentence():
    for index, item in enumerate(raw_file()):
        assert set(item) == {"at", "kind", "section", "text", "by"}, index
        assert item["kind"] in changes.KINDS, index
        assert item["section"] in changes.SECTIONS, index
        at = datetime.fromisoformat(item["at"])
        assert 0 < len(item["text"]) <= changes.text_limit(at), index
        assert datetime.fromisoformat(item["at"]).tzinfo is not None, index


def test_the_file_runs_oldest_to_newest_and_nothing_is_dated_ahead_of_the_clock():
    stamps = [datetime.fromisoformat(item["at"]) for item in raw_file()]
    assert stamps == sorted(stamps)
    assert stamps[-1] <= now_kyiv()


def test_the_sections_are_the_panel_and_the_places_outside_it():
    assert set(PANEL_SECTIONS) <= set(changes.SECTIONS)
    assert "changes" in PANEL_SECTIONS
    assert not set(PANEL_SECTIONS) & set(changes.OUTSIDE_AREAS)


def test_from_ju_on_a_sentence_keeps_to_400_and_the_history_is_kept_whole():
    assert changes.text_limit(changes.STRICT_FROM) == changes.MAX_TEXT == 400
    older = [e for e in changes.entries() if e.at < changes.STRICT_FROM]
    assert max(len(e.text) for e in older) > changes.MAX_TEXT  # nothing was cut
    assert all(
        len(e.text) <= changes.MAX_TEXT for e in changes.entries() if e.at >= changes.STRICT_FROM
    )


def test_ju_writes_its_own_entry():
    texts = [e.text for e in changes.entries()]
    assert any(t.startswith("«Нововведення» тепер окремий розділ панелі") for t in texts)


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        ({}, "must be a list"),
        ([{"at": "2026-10-01T10:00:00+03:00", "kind": "new", "section": "main"}], "exactly"),
        (
            [
                {
                    "at": "2026-10-01T10:00:00",
                    "kind": "new",
                    "section": "main",
                    "text": "a",
                    "by": "b",
                }
            ],
            "no offset",
        ),
        (
            [
                {
                    "at": "2026-10-01T10:00+03:00",
                    "kind": "odd",
                    "section": "main",
                    "text": "a",
                    "by": "b",
                }
            ],
            "unknown kind",
        ),
        (
            [
                {
                    "at": "2026-10-01T10:00+03:00",
                    "kind": "new",
                    "section": "moon",
                    "text": "a",
                    "by": "b",
                }
            ],
            "unknown section",
        ),
        (
            [
                {
                    "at": "2026-10-20T10:00+03:00",
                    "kind": "new",
                    "section": "main",
                    "text": "x" * 401,
                    "by": "b",
                }
            ],
            "longer than",
        ),
        (
            [
                {
                    "at": "2026-10-02T10:00+03:00",
                    "kind": "new",
                    "section": "main",
                    "text": "a",
                    "by": "b",
                },
                {
                    "at": "2026-10-01T10:00+03:00",
                    "kind": "new",
                    "section": "main",
                    "text": "a",
                    "by": "b",
                },
            ],
            "older than",
        ),
    ],
)
def test_a_broken_file_is_refused_with_the_entry_named(raw, words):
    with pytest.raises(changes.ChangesFileError, match=words):
        changes.parse(raw)


# ---------------------------------------------------------------------------
# GET /changes, «Прочитано», the session
# ---------------------------------------------------------------------------


@pytest.mark.db
async def test_the_list_answers_the_version_the_entries_newest_first_and_the_vocabulary(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="6400001")

    resp = await client.get(LIST, headers=auth_cookie(boss))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["version"] == "dev"
    assert body["built_at"] is None
    assert body["seen_at"] is None
    assert [k["label"] for k in body["kinds"]] == ["Нове", "Виправлено", "Змінено", "Прибрано"]
    sections = {s["id"]: s for s in body["sections"]}
    assert sections["changes"] == {"id": "changes", "label": "Нововведення", "panel": True}
    assert sections["station"]["panel"] is False
    stamps = [datetime.fromisoformat(e["at"]) for e in body["entries"]]
    assert len(stamps) == len(changes.entries())
    assert stamps == sorted(stamps, reverse=True)


@pytest.mark.db
async def test_a_release_image_says_its_version_and_build_time(
    client, make_worker, auth_cookie, monkeypatch
):
    monkeypatch.setenv("APP_VERSION", "1.02.07")
    monkeypatch.setenv("APP_BUILT_AT", "2026-10-16T14:58:00Z")
    boss = await make_worker("super_admin", tg_chat_id="6400002")

    listed = (await client.get(LIST, headers=auth_cookie(boss))).json()
    session = (await client.get(SESSION, headers=auth_cookie(boss))).json()

    assert listed["version"] == session["version"] == "1.02.07"
    assert datetime.fromisoformat(listed["built_at"]) == datetime.fromisoformat(
        "2026-10-16T14:58:00+00:00"
    )
    assert session["built_at"] == listed["built_at"]


@pytest.mark.db
async def test_the_session_says_dev_on_a_local_build(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6400003")

    session = (await client.get(SESSION, headers=auth_cookie(boss))).json()

    assert session["version"] == "dev"
    assert session["built_at"] is None


@pytest.mark.db
async def test_the_list_is_behind_the_panels_door(client, make_worker, auth_cookie):
    worker = await make_worker("worker")

    assert (await client.get(LIST)).status_code == 401
    assert (await client.get(LIST, headers=auth_cookie(worker))).status_code == 403


@pytest.mark.db
async def test_read_at_the_new_path_and_at_the_old_one_both_land_on_the_list(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="6400004")
    headers = auth_cookie(boss)
    first = datetime.fromisoformat("2026-10-01T10:00:00+03:00")
    later = datetime.fromisoformat("2026-10-05T10:00:00+03:00")

    saved = await client.post(SEEN, json={"up_to": first.isoformat()}, headers=headers)
    assert saved.status_code == 200, saved.text
    assert datetime.fromisoformat(saved.json()["seen_changes_at"]) == first
    listed = (await client.get(LIST, headers=headers)).json()
    assert datetime.fromisoformat(listed["seen_at"]) == first

    legacy = await client.put(LEGACY_SEEN, json={"up_to": later.isoformat()}, headers=headers)
    assert legacy.status_code == 200, legacy.text
    listed = (await client.get(LIST, headers=headers)).json()
    assert datetime.fromisoformat(listed["seen_at"]) == later


@pytest.mark.db
async def test_read_refuses_a_time_without_a_zone_and_a_stranger(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin", tg_chat_id="6400005")

    no_zone = await client.post(
        SEEN, json={"up_to": "2026-10-01T10:00:00"}, headers=auth_cookie(boss)
    )
    stranger = await client.post(SEEN, json={"up_to": "2026-10-01T10:00:00+03:00"})

    assert no_zone.status_code == 422
    assert stranger.status_code == 401


# ---------------------------------------------------------------------------
# The workbook
# ---------------------------------------------------------------------------


async def fetch(client, headers, **params):
    resp = await client.get(EXPORT, params=params, headers=headers)
    book = openpyxl.load_workbook(io.BytesIO(resp.content)) if resp.status_code == 200 else None
    return resp, book


@pytest.mark.db
async def test_the_workbook_has_the_title_the_summary_and_the_table(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="6400006")

    resp, book = await fetch(
        client, auth_cookie(boss), **{"from": "2026-10-16", "to": "2026-10-16"}
    )

    assert resp.status_code == 200, resp.text
    assert "filename*=UTF-8''" in resp.headers["content-disposition"]
    assert book is not None
    assert book.sheetnames == ["Нововведення"]
    sheet = book["Нововведення"]
    assert sheet["A1"].value == "Нововведення сайту за 16.10.2026 – 16.10.2026"
    rows = changes.select_entries(date(2026, 10, 16), date(2026, 10, 16))
    assert sheet["A2"].value.startswith(
        f"Версія на момент вивантаження: dev · записів: {len(rows)}"
    )
    assert [c.value for c in sheet[3]] == changes_export.HEADERS
    assert sheet.freeze_panes == "A4"
    assert sheet.auto_filter.ref is not None
    data = list(sheet.iter_rows(min_row=4, values_only=True))
    assert len(data) == len(rows) > 0
    first = data[0]
    newest = rows[0]
    assert first[0].date() == date(2026, 10, 16)
    assert first[1] == "П'ятниця"
    assert first[2] == newest.at.strftime("%H:%M")
    assert first[3] == changes.KINDS[newest.kind]
    assert first[4] == changes.SECTIONS[newest.section]
    assert first[5] == newest.text
    assert first[6] == "Стас, програміст"


@pytest.mark.db
async def test_the_workbook_takes_the_tabs_kind_and_section(client, make_worker, auth_cookie):
    boss = await make_worker("programmer", tg_chat_id="6400007")

    _resp, book = await fetch(client, auth_cookie(boss), kind="fixed")
    kinds = {row[3] for row in book["Нововведення"].iter_rows(min_row=4, values_only=True)}
    assert kinds == {"Виправлено"}

    _resp, book = await fetch(client, auth_cookie(boss), section="personnel")
    sections = {row[4] for row in book["Нововведення"].iter_rows(min_row=4, values_only=True)}
    assert sections == {"Розподіл"}


@pytest.mark.db
async def test_without_a_period_the_title_runs_from_the_first_entry_to_today(
    client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin", tg_chat_id="6400008")

    _resp, book = await fetch(client, auth_cookie(boss))

    first = changes.entries()[0].at.strftime("%d.%m.%Y")
    today = now_kyiv().strftime("%d.%m.%Y")
    assert book["Нововведення"]["A1"].value == f"Нововведення сайту за {first} – {today}"
    rows = list(book["Нововведення"].iter_rows(min_row=4, values_only=True))
    assert len(rows) == len(changes.entries())


@pytest.mark.db
async def test_the_workbook_is_the_directors_and_the_programmers(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead", tg_chat_id="6400009")

    resp, _ = await fetch(client, auth_cookie(lead))

    assert resp.status_code == 403
    assert resp.json()["detail"] == EXPORT_REFUSAL


@pytest.mark.db
@pytest.mark.parametrize(
    ("params", "detail"),
    [
        ({"from": "16.10.2026"}, BAD_DAY.format(value="16.10.2026")),
        ({"from": "2026-10-17", "to": "2026-10-16"}, BAD_PERIOD),
        ({"kind": "odd"}, BAD_KIND.format(value="odd")),
    ],
)
async def test_a_bad_filter_is_refused_with_the_sentence(
    client, make_worker, auth_cookie, params, detail
):
    boss = await make_worker("super_admin", tg_chat_id="6400010")

    resp, _ = await fetch(client, auth_cookie(boss), **params)

    assert resp.status_code == 422
    assert resp.json()["detail"] == detail


def test_a_sentence_beginning_with_equals_opens_as_text():
    entry = changes.Entry(
        at=datetime.fromisoformat("2026-10-16T10:00:00+03:00"),
        kind="new",
        section="main",
        text='=HYPERLINK("http://x")',
        by="Стас, програміст",
    )
    export = changes_export.Export(date(2026, 10, 16), date(2026, 10, 16), "t", "s", [entry])

    book = openpyxl.load_workbook(changes_export.build(export))

    cell = book["Нововведення"]["F4"]
    assert cell.data_type == "s"
    assert cell.value == entry.text


# ---------------------------------------------------------------------------
# The release line
# ---------------------------------------------------------------------------


async def release_lines(db) -> list[AdminActionLog]:
    result = await db.execute(
        select(AdminActionLog).where(AdminActionLog.action_type == changes.RELEASE_ACTION)
    )
    return list(result.scalars())


@pytest.mark.db
async def test_the_release_line_is_written_once_per_version(db, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "9.98.01")
    before = len(await release_lines(db))

    assert await changes.record_release(db) is True
    assert await changes.record_release(db) is False  # the same image restarted
    lines = await release_lines(db)
    assert len(lines) == before + 1
    assert lines[-1].admin_name == "Система"
    assert lines[-1].description == "Сайт оновлено до версії 9.98.01"
    await db.refresh(lines[-1])
    assert lines[-1].keep_forever is True

    monkeypatch.setenv("APP_VERSION", "9.98.02")
    assert await changes.record_release(db) is True
    # A rollback to the previous image is a release of its own.
    monkeypatch.setenv("APP_VERSION", "9.98.01")
    assert await changes.record_release(db) is True
    assert len(await release_lines(db)) == before + 3


@pytest.mark.db
async def test_a_local_build_writes_no_release_line(db):
    before = len(await release_lines(db))

    assert await changes.record_release(db) is False
    assert len(await release_lines(db)) == before


# ---------------------------------------------------------------------------
# The version a deploy run gets, and the completeness warning
# ---------------------------------------------------------------------------

needs_scripts = pytest.mark.skipif(
    not (SCRIPTS / "release_version.sh").exists() or shutil.which("bash") is None,
    reason="the repo's scripts/ and bash are not here (the image carries Backend/ alone)",
)


def release_version(run: int, version_json: Path) -> subprocess.CompletedProcess:
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(  # noqa: S603 — fixed argv, our own script, the bash on PATH
        [bash, str(SCRIPTS / "release_version.sh"), str(run), str(version_json)],
        capture_output=True,
        text=True,
        timeout=60,
    )


@needs_scripts
@pytest.mark.parametrize(
    ("line", "base", "run", "expected"),
    [("1.02", 396, 403, "1.02.07"), ("1.02", 396, 448, "1.02.52"), ("1.03", 470, 471, "1.03.01")],
)
def test_a_deploy_run_gets_its_version(tmp_path, line, base, run, expected):
    version_json = tmp_path / "VERSION.json"
    version_json.write_text(json.dumps({"line": line, "base_run": base}), encoding="utf-8")

    done = release_version(run, version_json)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == expected


@needs_scripts
def test_a_run_not_after_the_base_is_refused(tmp_path):
    version_json = tmp_path / "VERSION.json"
    version_json.write_text('{"line": "1.02", "base_run": 396}', encoding="utf-8")

    assert release_version(396, version_json).returncode != 0


@needs_scripts
def test_the_repo_version_file_parses():
    assert release_version(10_000, REPO / "VERSION.json").stdout.startswith("1.")


def load_check_script():
    path = SCRIPTS / "check_changes_entry.py"
    if not path.exists():
        pytest.skip("the repo's scripts/ is not here (the image carries Backend/ alone)")
    spec = importlib.util.spec_from_file_location("check_changes_entry", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_the_warning_names_product_files_of_a_push_without_an_entry():
    check = load_check_script()
    changed = [
        "Backend/services/payroll.py",
        "Backend/tests/test_payroll.py",
        "Frontend/src/features/x/Tab.tsx",
        "Frontend/src/features/x/Tab.test.tsx",
        "docs/frontend.md",
        "Backend/data/changes.json",
        ".github/workflows/deploy.yml",
    ]

    assert check.missing_entry(changed, 72, 72) == [
        "Backend/services/payroll.py",
        "Frontend/src/features/x/Tab.tsx",
    ]
    assert check.missing_entry(changed, 72, 73) == []
    assert check.missing_entry(["docs/ci.md", "Backend/tests/conftest.py"], 72, 72) == []
