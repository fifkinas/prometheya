"""One verdict for every route a hidden person could be read through («Ж-15c» step 8).

`docs/auth.md` «What a hidden person may look like: six kinds» is the rule; this
is the proof that no route was forgotten. Every GET route of the application is
called over `tests/stealth_walk_seed.py`, a plant where two hidden people left a
trace in every place, and the whole answer is searched for them. A route with no
line in the tables fails, and so does a line that matches no route: whoever adds
a route decides, in this file, how a hidden person looks in it.

`below` is rank 4 with every right a person of that rank can hold, `above` is
rank 5 and is the CONTROL: an answer without a hidden person proves something
only when the same answer has him for the reader above the gate. `below_plain`
holds the shipped bundle and nothing else, for the leak that exists only
without a right.
"""

import io
import json
import re
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import unquote

import pytest
import pytest_asyncio
from openpyxl import load_workbook

from core.permissions import Permission
from core.timeutils import today_kyiv
from main import app
from services import request_files
from services.worker_requests import KIND_RIGHT
from tests import stealth_walk_seed as seed
from tests.stealth_walk_seed import Plant, Seed, clear_budgets, unhide
from tests.test_route_gates import _routes

API = "/api/v1"

# ---------------------------------------------------------------------------
# The table. A path is written without «/api/v1»; the reason says what a hidden
# person would be in the answer, or why there is no place for one.
# ---------------------------------------------------------------------------

# 200 below the gate and nobody hidden in it; `above` finds one.
PEOPLE = {
    "/accesses": "the owner, the holders, whoever rotated it",
    "/accesses/offboardings": "whoever left, the step's assignee and its doer",
    "/admin/badges/sheet/people": "the people a sheet of badges can be printed for",
    "/admin/devices": "whoever registered or revoked a PC",
    "/admin/devices/not-from-plant": "the owner of the phone",
    "/admin/devices/phones": "the owner of the phone",
    "/admin/devices/tablets/screens": "whoever moved the switch",
    "/admin/export/logs": "whose labels, and who printed them",
    "/admin/export/stats": "the worker of the row",
    "/admin/export/workers": "the roster, with phones",
    "/admin/label-layouts/{kind}": "the author of a version",
    "/admin/leaderboard": "the roster",
    "/admin/people-journal": "the subject and the actor",
    "/admin/post-requests": "whoever asked to delete the post",
    "/admin/printers/agents": "whoever registered or revoked the PC",
    "/admin/trainee-promotions": "the trainee",
    "/admin/workers/archived": "the archive",
    "/admin/workers/duplicates": "both cards of a pair, and who called them different",
    "/admin/workers/failed-trainees": "the archive of the trainees",
    "/admin/workers/removals": "the removed card, the kept one, whoever removed it",
    "/catalog/layer-labels": "the last editor",
    "/catalog/part-rules": "the author of the rule",
    "/catalog/{owner_kind}/{owner_id}/model3d/pending": "whoever uploaded the model",
    "/director/action-logs": "the actor, the subject and the text",
    "/director/action-logs/export.xlsx": "the same lines in a workbook",
    "/director/analytics/output": "the people of the chart",
    "/director/analytics/prints": "whose labels, and who printed them",
    "/director/analytics/quality": "the people of the chart",
    "/director/batteries/{battery_id}/details": "the doer of a rename, a norm, a photo",
    "/director/batteries/{battery_id}/norms": "whoever set the norm",
    "/director/export/warehouse.xlsx": "the recorder and the counterparty",
    "/director/quality/alerts": "the person of the alert",
    "/director/salary/runs": "whoever ran the workbook",
    "/director/shifts/live-attendance": "the people of the day and its foreman",
    "/director/timesheet/{work_date}/exports": "whoever exported",
    "/director/warehouse/transactions": "the recorder and the counterparty",
    "/director/warehouses": "the keeper",
    "/foreman/device-requests": "the owner of a new phone",
    "/foreman/shift/current": "a marked person, and the foreman of the other shift",
    "/foreman/shift/{shift_id}/readonly": "the marks, the output and the foreman",
    "/foreman/trainee-promotions": "the trainee",
    "/orders": "whoever placed, shipped or cancelled",
    "/orders/{order_id}": "the same, with the files and the changes",
    "/orders/{order_id}/units": "whoever made the last scan of a pack",
    "/production/dashboard": "the people of the board",
    "/production/hall": "whoever saved the drawing",
    "/production/people/norm-balance": "whoever reset the count",
    "/production/people/productivity": "the people of the period",
    "/production/printed": "whose label it is",
    "/production/printed/discarded": "whose label, and who wrote it off",
    "/production/printed/erased": "whose label, and who erased it",
    "/production/rack": "whoever left the pack",
    "/production/reconcile": "the row of the person",
    "/production/reconcile/exit": "the worst row of the day",
    "/production/refusals": "the person, and the name inside the sentence",
    "/production/refusals.xlsx": "the same in a workbook",
    "/production/units/{serial}/timeline": "whoever made, corrected or wrote off",
    "/shipments": "whoever shipped",
}

# 200 with nobody hidden for either reader. The day `above` finds one, the line
# belongs to PEOPLE.
OWN = "the reader's own"
SETTING = "a setting, no person in it"
LIST = "a dictionary, no person in it"
NEVER_LISTED = "a hidden person is left out of this list for every rank"
NOBODY = {
    "/": "a greeting",
    "/admin/devices/pcs/{agent_id}/sticker": "a PC and its printer",
    "/admin/devices/tablets/pin": SETTING,
    "/admin/devices/touches": "counts per table",
    "/admin/home-login": SETTING,
    "/admin/kiosk-password": SETTING,
    "/admin/label-layouts": LIST,
    "/admin/label-run-default": SETTING,
    "/admin/printers": LIST,
    "/admin/printers/discover": "devices on the bus",
    "/admin/printers/name-fit": "article names",
    "/admin/roles": LIST,
    "/admin/shift-schedule": SETTING,
    "/admin/specializations": LIST,
    "/admin/specializations/manage": LIST,
    "/admin/specializations/{spec_id}/permissions": "the rights of a post",
    "/admin/workers/incomplete": NEVER_LISTED,
    "/admin/workers/similar": "says that a card exists for the name the reader typed, never whose",
    "/admin/workers/trainee-employment": NEVER_LISTED,
    "/assistant/settings": SETTING,
    "/assistant/status": SETTING,
    "/assistant/threads": OWN,
    "/assistant/threads/{thread_id}": OWN,
    "/audio/plays": "announcements",
    "/audio/quota": "a figure",
    "/audio/radio/status": "the player",
    "/audio/settings": SETTING,
    "/audio/slots": "announcements",
    "/audio/stations": LIST,
    "/audio/voices": LIST,
    "/auth/check": OWN,
    "/auth/device-status/{request_id}": "a verdict on the asking phone, no name",
    "/auth/devices": OWN,
    "/auth/my-badge": OWN,
    "/auth/notification-prefs": OWN,
    "/auth/profile": OWN,
    "/auth/profile/attendance": OWN,
    "/auth/profile/home-login": OWN,
    "/auth/profile/pay": OWN,
    "/auth/profile/production": OWN,
    "/auth/profile/production/days": OWN,
    "/auth/profile/promotion": OWN,
    "/auth/profile/requests": OWN,
    "/auth/profile/table": OWN,
    "/auth/role-notice": OWN,
    "/auth/sessions": OWN,
    "/auth/station-pin": OWN,
    "/catalog/models/lagging": "article names",
    "/catalog/{owner_kind}/{owner_id}/model3d/tuning": "the parts of a model",
    "/changes": "the news; «Стас, програміст» is a signature, not a card",
    "/director/analytics/phases": "totals per stage",
    "/director/arrival-orders": "orders, no doer",
    "/director/audio-status": "the sound card",
    "/director/batteries": LIST,
    "/director/batteries/parse": "a parsed article name",
    "/director/batteries/title-fit": "a measured article name",
    "/director/battery-colors": LIST,
    "/director/cell-manufacturers": LIST,
    "/director/cells": LIST,
    "/director/export-settings": SETTING,
    "/director/host-load": "the server",
    "/director/material-kinds": LIST,
    "/director/materials": LIST,
    "/director/merge-settings": SETTING,
    "/director/premiums/settings": SETTING,
    "/director/production-today": "totals of the day",
    "/director/quality-today": "totals of the day",
    "/director/quality/reasons": LIST,
    "/director/scan-write-offs": "materials per day",
    "/director/shifts/live": (
        "left out, except a hidden foreman who chose to be shown, from rank 5 "
        "(`test_stealth_reads.py`)"
    ),
    "/director/specs": LIST,
    "/director/warehouse-settings": SETTING,
    "/director/warehouse/people": NEVER_LISTED,
    "/director/weight-units": LIST,
    "/director/work-breaks": LIST,
    "/foreman/batteries/active": LIST,
    "/foreman/check-session": OWN,
    "/foreman/defect-reasons": LIST,
    "/foreman/orders/active": "orders, no doer",
    "/foreman/shift/current/day": NEVER_LISTED,
    "/foreman/warehouse/materials": LIST,
    "/foreman/warehouse/my-moves": OWN,
    "/foreman/warehouse/warehouses": "the names of the warehouses, no keeper",
    "/foreman/workers": NEVER_LISTED,
    "/health": "the server",
    "/health/floor-quiet": "yes or no",
    "/hik/events/summary": "counts of the entrance",
    "/instructions": "titles, no author",
    "/instructions/{instruction_id}": "the text, no author",
    "/order-drafts": OWN,
    "/order-drafts/{token}": OWN,
    "/order-insight/battery/{battery_id}": NEVER_LISTED,
    "/order-insight/trend": "totals per day",
    "/orders/articles": LIST,
    "/orders/counts": "totals",
    "/orders/customers": "customers",
    "/orders/export.xlsx": "orders, no doer",
    "/people/me/profile": OWN,
    "/print/batteries": LIST,
    "/production/batteries": LIST,
    "/production/charts": NEVER_LISTED,
    "/production/creditable": NEVER_LISTED,
    "/production/defect-options": LIST,
    "/production/defect-reasons": LIST,
    "/production/label-runs": "runs by table, no person",
    "/production/label-runs/{run_id}": "the labels of a run, no person",
    "/production/my-table/batteries": OWN,
    "/production/my-table/defect-reasons": LIST,
    "/production/my-table/run": OWN,
    "/production/my-table/runs/{run_id}": OWN,
    "/production/my-table/table-labels": OWN,
    "/production/my-table/units": OWN,
    "/production/posts": LIST,
    "/production/printers": LIST,
    "/production/runs/{run_id}": "the labels of a run, no person",
    "/production/seatable": NEVER_LISTED,
    "/production/settings": SETTING,
    "/production/station/{code}/orders": "orders, no doer",
    "/production/table-labels": "the labels of a table, no person",
    "/production/table-run": "the run of a table, no person",
    "/production/unattributed": "scans nobody made",
    "/production/units": "serials",
    "/production/units/change-battery/options": LIST,
    "/production/workplaces/devices": "tables and their machines",
}

# About ONE person: the answer for a hidden one is the answer for an id nobody
# has. The value says who the walk asks about; everything else is checked for
# every hidden person of the plant.
LEFT = "leaver"
HERE = "marker"
GONE = {
    "/accesses/offboardings/worker/{worker_id}": LEFT,
    "/admin/worker/{worker_id}/archived-card": LEFT,
    "/admin/worker/{worker_id}/badge": HERE,
    "/admin/worker/{worker_id}/contacts": HERE,
    "/admin/worker/{worker_id}/journal": HERE,
    "/admin/worker/{worker_id}/permissions": HERE,
    "/admin/worker/{worker_id}/station-pin": HERE,
    "/admin/workers/{worker_id}/merge-preview": HERE,
    "/admin/workers/{worker_id}/remove-empty-preview": HERE,
    "/director/worker/{worker_id}/attendance-history": HERE,
    "/people/{worker_id}/profile": HERE,
    "/production/norms/{worker_id}": HERE,
    "/production/people/{worker_id}/norm-balance": HERE,
    "/production/people/{worker_id}/productivity": HERE,
    "/production/worker/{worker_id}": HERE,
    "/production/worker/{worker_id}/days": HERE,
    "/production/worker/{worker_id}/foreman-lines": HERE,
    "/stats/{target_worker_code}": HERE,
}

# Pay names every person it is about (kind f); its doers are masked.
NAMED_PAY = {
    "/admin/worker/{worker_id}/pay-rate": "his rate, by his id",
    "/director/export/salary": "the payroll",
    "/director/export/salary/worker/{worker_id}": "his pay sheet",
    "/director/pay-rates": "who has a personal rate",
    "/director/payments": "whom the plant owes",
    "/director/payments/worker/{worker_id}": "his days and payouts",
    "/director/premiums": "whose premium is open",
    "/director/premiums/receipts": "the paid premiums",
    "/director/premiums/worker/{worker_id}": "his premium days",
}

# The timesheet workbooks are the plant's paper and are not narrowed.
NAMED_WHOLE = {
    "/admin/export/daily_shift": "the day's timesheet",
    "/director/export/attendance": "the day's attendance",
    "/director/export/attendance-by-employment": "the same by papers",
    "/director/export/day-book": "the period's timesheet",
    "/director/export/day-book-by-employment": "the same by papers",
    "/director/export/output": "the period's output",
}

# The exact refusal a reader below the gate gets, and why it is the whole answer.
HIK = "Hik-Connect відкривають лише керівник зміни, директор і програміст."
ENTRANCE = "Прохідну відкривають лише керівник зміни, директор і програміст."
BOARD = "Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст."
WINDOWS = "Вікна зберігання даних змінюють керівник зміни, директор і програміст"
BACKUP = "Резервні копії бази робить і завантажує лише програміст"
AGENT = "Ключ агента не діє. Зареєструйте агент новим кодом із панелі."
SIGN_IN = "Потрібна авторизація"
REFUSED = {
    "/agent/release/agent.py": (401, AGENT),
    "/agent/release/agent.py.sig": (401, AGENT),
    "/director/backup": (403, BACKUP),
    "/director/backup/download/{token}": (403, BACKUP),
    "/director/changes/export.xlsx": (
        403,
        "Нововведення вивантажують лише директор і програміст.",
    ),
    "/director/hik/catalog": (403, HIK),
    "/director/hik/preview": (403, HIK),
    "/director/hik/state": (403, HIK),
    "/director/retention-windows": (403, WINDOWS),
    "/director/retention-windows/preview": (403, WINDOWS),
    "/floor/live": (403, "Відмова в доступі. Потрібне право: view_floor"),
    "/hik/events/day": (403, ENTRANCE),
    "/hik/events/export.xlsx": (403, ENTRANCE),
    "/hik/events/workers/{worker_id}/days": (403, ENTRANCE),
    "/home/check": (401, SIGN_IN),
    "/home/pay": (401, SIGN_IN),
    "/home/production": (401, SIGN_IN),
    "/home/production/days": (401, SIGN_IN),
    "/home/profile": (401, SIGN_IN),
    "/home/requests": (401, SIGN_IN),
    "/personnel/board": (403, BOARD),
    "/personnel/board/export.xlsx": (403, BOARD),
    "/personnel/days": (403, BOARD),
    "/personnel/tables": (403, BOARD),
    "/production/printed/erasable": (403, "Відмова в доступі. Потрібне право: erase_labels"),
    "/production/station/{code}/day": (404, "Історію дня показує лише екран цього столу"),
    "/production/station/{code}/people/{worker_id}/photo": (404, "Фото не знайдено"),
}

# Neither text nor a workbook: nothing in it can be searched, so the reason
# says why it names nobody.
BINARY = {
    "/admin/workers/{worker_id}/photo/source": "the photo right, 8.12 D2",
    "/audio/gong": "a sound",
    "/audio/slots/{slot_id}/audio": "an announcement",
    "/audio/voices/{voice_id}/preview": "a voice sample, stored by the seed",
    "/auth/profile/requests/files/{file_id}": "a file of the reader's own ask",
    "/catalog/{owner_kind}/{owner_id}/model3d/pending/file": "a model",
    "/catalog/{owner_kind}/{owner_id}/{kind}": "a picture of an article",
    "/catalog/{owner_kind}/{owner_id}/{kind}/thumb": "a picture of an article",
    "/director/worker-requests/files/{file_id}": "a picture somebody attached to an ask",
    "/instructions/media/{media_id}": "a picture of an instruction",
    "/instructions/media/{media_id}/thumb": "a picture of an instruction",
    "/orders/{order_id}/files/{file_id}": "an invoice",
    "/orders/{order_id}/trucks/{truck_id}/files/{file_id}": "a waybill",
    "/production/workplaces/qr-sheet.png": "the codes of the tables",
    "/production/workplaces/{workplace_id}/qr.png": "the code of a table",
}

# A verdict of one route.
PAY_KINDS = {"/director/worker-requests": "a pay ask names its asker, any other ask does not"}
PHOTO_ONLY = {"/admin/people/photo-only": "the photo right, 8.12 D2"}
OWNER = {
    "/workers/{worker_id}/photo": (
        "«everyone signed in may read any photograph», 25.08.2026; asked again on 24.12.2026"
    )
}
UNREACHED = {
    "/foreman/auth-status/{poll_token}": "the poll of a login: whoever holds the token gets a cookie",
    "/hik/events/webhook": "answers Hik by a secret no test holds",
}

# Until «Ж-15c» step B nulls it, the id of a masked sitter still travels here,
# and nothing else of him does. The list can only shrink.
UNTIL_STEP_B = {
    "/auth/profile/tables": "the table's occupant",
    "/production/station/{code}": "the binding",
    "/production/workplace/{code}": "the occupant",
    "/production/workplaces": "the binding",
}

GROUPS: dict[str, dict[str, Any]] = {
    "PEOPLE": PEOPLE,
    "NOBODY": NOBODY,
    "GONE": GONE,
    "NAMED_PAY": NAMED_PAY,
    "NAMED_WHOLE": NAMED_WHOLE,
    "REFUSED": REFUSED,
    "BINARY": BINARY,
    "PAY_KINDS": PAY_KINDS,
    "PHOTO_ONLY": PHOTO_ONLY,
    "OWNER": OWNER,
    "UNREACHED": UNREACHED,
    "UNTIL_STEP_B": UNTIL_STEP_B,
}

# A route that answers something else than 200 when it is well.
STATUS = {"/health": 503}  # no scheduler runs under pytest

# ---------------------------------------------------------------------------
# How a route is reached
# ---------------------------------------------------------------------------

# A path parameter that means one thing everywhere. The rest come from the
# plant's rows, by the parameter's own name.
PATH_VALUES: dict[str, Any] = {
    "worker_id": seed.MARKER_ID,
    "target_worker_code": seed.MARKER_CODE,
    "owner_kind": "battery",
    "kind": "photo",
    "token": seed.DRAFT_TOKEN,
    "voice_id": seed.VOICE,
    "poll_token": "nobody-signs-in",
}
# A route whose parameter means another thing: the name of a row of the plant.
ROUTE_ROWS = {
    "/auth/profile/requests/files/{file_id}": {"file_id": "ask_below_file"},
    "/catalog/{owner_kind}/{owner_id}/model3d/pending": {"owner_id": "battery_id"},
    "/catalog/{owner_kind}/{owner_id}/model3d/pending/file": {"owner_id": "battery_id"},
    "/catalog/{owner_kind}/{owner_id}/model3d/tuning": {"owner_id": "battery_id"},
    "/catalog/{owner_kind}/{owner_id}/{kind}": {"owner_id": "battery_id"},
    "/catalog/{owner_kind}/{owner_id}/{kind}/thumb": {"owner_id": "battery_id"},
    "/director/worker-requests/files/{file_id}": {"file_id": "ask_other_file"},
    "/orders/{order_id}/trucks/{truck_id}/files/{file_id}": {"file_id": "ttn_id"},
    "/production/my-table/runs/{run_id}": {"run_id": "own_run_id"},
}
ROUTE_VALUES = {"/admin/label-layouts/{kind}": {"kind": "unit_qr"}}


def query_of(path: str, plant: Plant) -> dict[str, Any]:
    """What the route asks for in its address, about the days and rows of the plant."""
    today = today_kyiv()
    now, before = today.isoformat(), (today - timedelta(days=1)).isoformat()
    period = {"start_date": before, "end_date": now}
    return {
        "/admin/devices/pcs/{agent_id}/sticker": {"printer_code": "walk_spec"},
        "/admin/export/daily_shift": {"target_date": now},
        "/admin/label-layouts/{kind}": {"w": 58, "h": 40},
        "/admin/printers/name-fit": {"printer_code": "walk_spec"},
        "/admin/workers/similar": {"name": seed.MARKER},
        "/admin/workers/{worker_id}/merge-preview": {"into": plant.ids["below_plain"]},
        "/director/action-logs/export.xlsx": {"date_from": before, "date_to": now},
        "/director/batteries/parse": {"name": "PRO-WALK-1"},
        "/director/batteries/title-fit": {"name": "PRO-WALK-1"},
        "/director/export/attendance": {"date": now},
        "/director/export/attendance-by-employment": {"date": now, "employment": "official"},
        "/director/export/day-book": period,
        "/director/export/day-book-by-employment": {**period, "employment": "official"},
        "/director/export/output": {"date": now},
        "/director/export/salary": period,
        "/director/export/salary/worker/{worker_id}": period,
        "/director/export/warehouse.xlsx": {"date_from": before, "date_to": now},
        "/director/payments": {"start": before, "end": now},
        "/director/payments/worker/{worker_id}": {"month": now},
        "/director/premiums/receipts": period,
        "/director/retention-windows/preview": {"kind": "sessions", "days": 30},
        "/orders/{order_id}/units": {"item_id": plant.rows["item_id"]},
        "/production/rack": {"stage": "welded", "battery_id": plant.rows["battery_id"]},
        "/production/runs/{run_id}": {"workplace_code": plant.rows["code"]},
        "/production/table-labels": {"workplace_code": plant.rows["code"]},
        "/production/table-run": {"workplace_code": plant.rows["code"]},
    }.get(path, {})


def get_routes() -> list[str]:
    """Every GET of the application, without the prefix the tables leave out."""
    return sorted(
        {path.removeprefix(API) for method, path, _ in _routes(app.routes) if method == "GET"}
    )


def address(path: str, plant: Plant, **asked: Any) -> str:
    """The route with a value in every parameter; a name with no value fails here."""
    values = {**plant.rows, **PATH_VALUES, **ROUTE_VALUES.get(path, {})}
    values |= {name: plant.rows[row] for name, row in ROUTE_ROWS.get(path, {}).items()}
    values |= asked
    filled = re.sub(r"\{(\w+)(?::\w+)?\}", lambda name: str(values[name[1]]), path)
    return filled if path in ("/", "/health") else API + filled


# ---------------------------------------------------------------------------
# What is looked for, and in what
# ---------------------------------------------------------------------------


def _word(value: str) -> re.Pattern[str]:
    """The value where no digit touches it: an id inside a longer number is no id."""
    return re.compile(rf"(?<!\d){re.escape(value)}(?!\d)", re.IGNORECASE)


HIDDEN_IDS = (seed.MARKER_ID, seed.LEAVER_ID, seed.FAILED_ID, seed.BARE_ID)
SUBJECT = {
    "id": re.compile(rf"(?<!\d)({'|'.join(map(str, HIDDEN_IDS))})(?!\d)"),
    # The surname alone finds the full name and «Прізвище І.» too.
    "name": re.compile(seed.SURNAME, re.IGNORECASE),
    "number": _word(seed.MARKER_CODE),
    "phone": re.compile(rf"{seed.MARKER_PHONE[1:]}|{seed.MARKER_PHONE[3:]}"),
    "address": re.compile(re.escape(seed.HIDDEN_MAIL), re.IGNORECASE),
    "chat": _word(seed.MARKER_CHAT),
}
DOER = {
    "doer's id": _word(str(seed.SCRIBE_ID)),
    "doer's name": re.compile(seed.SCRIBE_SURNAME, re.IGNORECASE),
}


def finds(body: str, needles: dict[str, re.Pattern[str]]) -> set[str]:
    return {name for name, needle in needles.items() if needle.search(body)}


def is_binary(res) -> bool:
    kind = res.headers.get("content-type", "")
    return not ("json" in kind or "spreadsheetml" in kind or kind.startswith("text/"))


def readable(res) -> str:
    """Everything a person could read in the answer, the name of the file too."""
    kind = res.headers.get("content-type", "")
    out = unquote(res.headers.get("content-disposition", "")) + "\n"
    if "json" in kind:
        return out + json.dumps(res.json(), ensure_ascii=False)
    if "spreadsheetml" in kind:
        book = load_workbook(io.BytesIO(res.content))
        cells = (
            str(cell)
            for sheet in book
            for row in sheet.iter_rows(values_only=True)
            for cell in row
            if cell is not None
        )
        return out + "\n".join([*book.sheetnames, *cells])
    return out if is_binary(res) else out + res.text


def pay_kinds_only(body: str) -> list[str]:
    """The asks a reader below the gate may not name the asker of, and does."""
    data = json.loads(body)["data"]
    rows = data["open"] + data["closed"]
    others = [row for row in rows if KIND_RIGHT[row["kind"]] is not Permission.EXPORT_SALARY]
    if not any(row["kind"] == "other" for row in others):
        return ["the marker's «інше» ask is not in the list"]
    return [
        f"an ask of kind {row['kind']} names {sorted(hit)}"
        for row in others
        if (hit := finds(json.dumps(row, ensure_ascii=False), SUBJECT))
    ]


class Walker:
    """One reader at a time over the same plant, and the list of what went wrong."""

    def __init__(self, client, db, plant: Plant) -> None:
        self.client, self.db, self.plant = client, db, plant
        self.wrong: list[str] = []

    async def get(self, path: str, reader: str, query: dict[str, Any] | None = None, **asked: Any):
        await clear_budgets()
        return await self.client.get(
            address(path, self.plant, **asked),
            params={**query_of(path, self.plant), **(query or {})},
            headers=self.plant.cookies[reader],
        )

    def judge(self, path: str, reader: str, ok: bool, said: str) -> None:
        if not ok:
            self.wrong.append(f"{path} [{reader}]: {said}")

    def report(self) -> None:
        assert not self.wrong, f"{len(self.wrong)} wrong:\n" + "\n".join(self.wrong)


@pytest.fixture(autouse=True)
def asks_on_a_shelf_of_our_own(monkeypatch, tmp_path):
    monkeypatch.setattr(request_files, "MEDIA_DIR", tmp_path)


@pytest_asyncio.fixture
async def walker(client, db, make_worker, device_cookie, tmp_path) -> Walker:
    return Walker(client, db, await Seed(db, make_worker, device_cookie, tmp_path).plant())


def lines() -> Iterator[tuple[str, str]]:
    for verdict, group in GROUPS.items():
        for path in group:
            yield path, verdict


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


def test_every_get_route_has_exactly_one_line():
    routes, written = set(get_routes()), [path for path, _ in lines()]

    assert sorted(routes - set(written)) == [], "a route with no verdict: decide and write its line"
    assert sorted(set(written) - routes) == [], "a line that matches no route"
    assert len(written) == len(set(written)), "a path stands on two lines"


@pytest.mark.db
@pytest.mark.asyncio
async def test_what_a_reader_below_the_gate_gets(walker):
    """The table, line by line, with `above` as the control of every line that needs one."""
    for path, verdict in lines():
        if verdict == "GONE":
            continue  # test_a_route_about_one_hidden_person_knows_nobody
        res = await walker.get(path, "below")
        body = readable(res)
        subject, doer = finds(body, SUBJECT), finds(body, DOER)

        def judge(ok: bool, said: str, path: str = path) -> None:
            walker.judge(path, "below", ok, said)

        if verdict == "REFUSED":
            status, detail = REFUSED[path]
            judge(res.status_code == status, f"{res.status_code}, not {status}: {body[:200]}")
            judge(detail in body, f"another refusal: {body[:200]}")
            judge(not subject | doer, f"the refusal names {sorted(subject | doer)}")
            continue
        if verdict == "UNREACHED":
            judge(not subject | doer, f"names {sorted(subject | doer)}")
            continue

        judge(res.status_code == STATUS.get(path, 200), f"{res.status_code}: {body[:200]}")
        judge(is_binary(res) == (verdict in ("BINARY", "OWNER")), "read as the wrong kind of file")
        if verdict in ("PEOPLE", "NOBODY", "BINARY", "OWNER"):
            judge(not subject | doer, f"names {sorted(subject | doer)}")
        elif verdict == "UNTIL_STEP_B":
            judge(subject == {"id"}, f"a masked sitter is his id alone, not {sorted(subject)}")
            judge(not doer, f"names {sorted(doer)}")
        elif verdict in ("NAMED_PAY", "NAMED_WHOLE"):
            judge(bool(subject), "the person it is about is missing")
            judge(not doer, f"names the hidden doer: {sorted(doer)}")
        elif verdict == "PAY_KINDS":
            judge(bool(subject), "the pay ask does not name its asker")
            judge(not doer, f"names the hidden doer: {sorted(doer)}")
            for said in pay_kinds_only(body):
                judge(False, said)
        elif verdict == "PHOTO_ONLY":
            keys = {tuple(sorted(row)) for row in json.loads(body)["data"]}
            allowed = {("full_name", "id", "photo_version", "post_label")}
            judge(keys == allowed, f"carries {sorted(keys)}")
            judge("name" in subject, "the marker is not there")
        if verdict in ("PEOPLE", "NOBODY"):
            control = await walker.get(path, "above")
            seen = finds(readable(control), SUBJECT | DOER)
            walker.judge(
                path,
                "above",
                bool(seen) == (verdict == "PEOPLE"),
                "the seed reaches nobody here" if not seen else f"make it PEOPLE: {sorted(seen)}",
            )
    walker.report()


def about(path: str, plant: Plant, who: str) -> dict[str, Any]:
    """The parameters that name a person, about this one."""
    return {"worker_id": plant.ids[who], "target_worker_code": plant.codes[who]}


def blank(body: str, plant: Plant, who: str) -> str:
    """The answer without the id or the number the reader asked about himself."""
    return body.replace(str(plant.ids[who]), "·").replace(plant.codes[who], "·")


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["below", "below_plain"])
async def test_a_route_about_one_hidden_person_knows_nobody(walker, reader):
    """Status and body are what an id nobody has gets, and the route does answer."""
    plant = walker.plant

    async def answer(path: str, who: str, asker: str) -> tuple[int, str]:
        res = await walker.get(path, asker, **about(path, plant, who))
        return res.status_code, blank(readable(res), plant, who)

    # For somebody without the photo right a photo door is one more of these.
    doors = {"/admin/workers/{worker_id}/photo/source": HERE} if reader == "below_plain" else {}
    for path, subject in (GONE | doors).items():
        nobody = await answer(path, "nobody", reader)
        for who in ("marker", "leaver", "failed", "bare"):
            got = await answer(path, who, reader)
            walker.judge(path, reader, got == nobody, f"{who}: {got} is not {nobody}")

        former = await answer(path, "former", reader)
        lead = await answer(path, "former", "above")
        visible = await answer(path, "former" if subject == LEFT else "seen", reader)
        # What is said about somebody visible names nobody hidden either.
        for read in (former, visible):
            named = finds(read[1], SUBJECT | DOER)
            walker.judge(path, reader, not named, f"a visible person's names {sorted(named)}")
        if reader == "below":
            walker.judge(path, reader, former[0] == lead[0], f"former: {former[0]}, not {lead[0]}")
            walker.judge(path, reader, visible[0] == 200, f"a visible person: {visible}")
        known = await answer(path, subject, "above")
        walker.judge(
            path,
            "above",
            known[0] == 200 and known != await answer(path, "nobody", "above"),
            f"the control knows nobody either: {known}",
        )
    walker.report()


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_reader_with_nothing_granted_gets_no_more(walker):
    """The shipped bundle: a refusal for a right he lacks, or the line's own verdict."""
    for path, verdict in lines():
        if verdict == "GONE" or path == "/admin/workers/{worker_id}/photo/source":
            continue  # test_a_route_about_one_hidden_person_knows_nobody
        res = await walker.get(path, "below_plain")
        found = finds(readable(res), SUBJECT | DOER)
        if verdict == "NAMED_WHOLE" and res.status_code == 200:
            found -= set(SUBJECT)
        elif verdict == "UNTIL_STEP_B":
            found -= {"id"}
        walker.judge(path, "below_plain", not found, f"{res.status_code} names {sorted(found)}")
        # Nobody seated him at a table, and another reader's draft is not his.
        fine = {200, 403} if verdict == "PEOPLE" else {200, 401, 403, 404, 409, STATUS.get(path)}
        if verdict != "UNREACHED":
            walker.judge(
                path,
                "below_plain",
                res.status_code in fine,
                f"{res.status_code}: {readable(res)[:200]}",
            )
    walker.report()


# A door only one kind of visitor opens, and whether a hidden person stands in
# it once he is no longer hidden.
OWN_DOORS = {
    "/agent/release/agent.py": ("agent", False),
    "/agent/release/agent.py.sig": ("agent", False),
    "/floor/live": ("partner", True),
    "/home/check": ("home", False),
    "/home/pay": ("home", False),
    "/home/production": ("home", False),
    "/home/production/days": ("home", False),
    "/home/profile": ("home", False),
    "/home/requests": ("home", False),
    "/production/station/{code}/day": ("kiosk", False),
}


@pytest.mark.db
@pytest.mark.asyncio
async def test_the_doors_of_one_visitor(walker):
    """An agent, a partner, a phone at home, a table's screen: `below` is refused there."""
    assert set(OWN_DOORS) <= set(REFUSED)
    # The day of a table is keyed by its sitter until step B.
    held = {"/production/station/{code}/day": {"id"}}
    for path, (visitor, _) in OWN_DOORS.items():
        res = await walker.get(path, visitor)
        walker.judge(path, visitor, res.status_code == 200, f"{res.status_code}: {res.text[:200]}")
        found = finds(readable(res), SUBJECT | DOER)
        walker.judge(path, visitor, found == held.get(path, set()), f"names {sorted(found)}")

    await unhide(walker.db, walker.plant, "marker", "scribe")
    for path, (visitor, named) in OWN_DOORS.items():
        if named:
            found = finds(readable(await walker.get(path, visitor)), SUBJECT | DOER)
            walker.judge(path, visitor, "name" in found, "the control names nobody either")
    walker.report()


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_table_s_screen_names_no_hidden_person(walker):
    """The kiosk cookie over every route: most are closed, and the open ones say nothing."""
    for path, verdict in lines():
        res = await walker.get(path, "kiosk")
        found = finds(readable(res), SUBJECT | DOER)
        if verdict == "UNTIL_STEP_B" or path == "/production/station/{code}/day":
            found -= {"id"}
        walker.judge(path, "kiosk", not found, f"{res.status_code} names {sorted(found)}")

    photo = "/production/station/{code}/people/{worker_id}/photo"
    hidden = await walker.get(photo, "kiosk")
    nobody = await walker.get(photo, "kiosk", worker_id=seed.NOBODY_ID)
    assert (hidden.status_code, hidden.json()) == (nobody.status_code, nobody.json())
    await unhide(walker.db, walker.plant, "marker")
    assert (await walker.get(photo, "kiosk")).status_code == 200
    walker.report()
