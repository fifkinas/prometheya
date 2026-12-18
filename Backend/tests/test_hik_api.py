"""The read side of the portal and the probe («ХК-2a», `services/hik_api.py`, `scripts/hik_probe.py`).

Every shape below is the third-party sketch's (`hcc_openapi_sketch_1018.md`:
`groups/search`, `accesslevel/list`, `persons/search`, the `errorCode` / `data`
envelope) or a defensive variant of it -- none is read from the guide. Each test
is marked `hk2b`: «ХК-2b» replaces them with the guide's recorded shapes, and
where the guide differs the guide wins.

`own_transport`: the shared httpx client is a recorder and the hosts end in
`.invalid`, so nothing leaves the machine.
"""

import importlib.util
import time
from datetime import date
from pathlib import Path

import httpx
import pytest

from core.redis_client import redis_client
from services import hik_api, hik_gateway, hik_sync
from services.hik_gateway import (
    HikCatalogItem,
    HikContractPending,
    HikRefused,
    HttpHikGateway,
    PortalDepartment,
)

pytestmark = [pytest.mark.own_transport, pytest.mark.hk2b]

BASE = "https://hik.invalid"
AREA = "https://area.invalid"


def token_body() -> dict:
    data = {"accessToken": "tok-1", "expireTime": int(time.time()) + 7 * 24 * 3600}
    return {"errorCode": "0", "data": {**data, "areaDomain": AREA}}


def page(rows: list[dict], *, key: str = "list", total: int | None = None) -> dict:
    data: dict = {key: rows}
    if total is not None:
        data["total"] = total
    return {"errorCode": "0", "success": True, "data": data}


class FakeTransport:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests: list[dict] = []

    async def request(self, method, url, *, json=None, params=None, headers=None):
        self.requests.append({"method": method, "url": url, "json": json})
        reply = self.replies.pop(0) if self.replies else (200, {})
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return httpx.Response(status, json=body, request=httpx.Request(method, url))


@pytest.fixture(autouse=True)
async def no_cached_token():
    await redis_client.delete(hik_gateway.TOKEN_KEY, hik_sync.LOCK_KEY)
    yield
    await redis_client.delete(hik_gateway.TOKEN_KEY, hik_sync.LOCK_KEY)


@pytest.fixture
def transport(monkeypatch):
    async def no_wait(seconds: float) -> None:
        return None

    monkeypatch.setattr(hik_gateway, "_sleep", no_wait)

    def install(*replies) -> FakeTransport:
        fake = FakeTransport(*replies)
        monkeypatch.setattr(hik_gateway.http, "get_client", lambda: fake)
        return fake

    return install


def gateway() -> HttpHikGateway:
    return HttpHikGateway("app-key-test", "secret-key-test", BASE)


SKETCH_PERSON = {
    "personId": "3f2a",
    "personCode": "E0000012",
    "firstName": "Олена",
    "lastName": "Коваленко",
    "groupId": "dep-1",
    "beginTime": "2026-01-01T00:00:00+02:00",
    "endTime": "2037-12-31T23:59:59+02:00",
    "faceUrl": "https://area.invalid/face/3f2a.jpg",
}


# ---- the calls -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("build", "path"),
    [
        (hik_api.list_departments_call, "/api/hccgw/person/v1/groups/search"),
        (hik_api.list_access_levels_call, "/api/hccgw/acspm/v1/accesslevel/list"),
        (hik_api.list_persons_call, "/api/hccgw/person/v1/persons/search"),
    ],
)
def test_each_list_is_one_post_on_the_sketchs_path_with_the_page(build, path):
    assert build(3) == hik_api.ApiCall(
        "POST", path, json={"pageNo": 3, "pageSize": hik_api.PAGE_SIZE}
    )


def test_the_read_side_is_no_longer_pending_and_the_writes_are():
    assert not {"list_departments", "list_access_levels", "list_persons"} & set(
        hik_api.PENDING_OPERATIONS
    )
    assert "add_person" in hik_api.PENDING_OPERATIONS


# ---- the persons ------------------------------------------------------------------


def test_a_person_in_the_sketchs_shape_is_read_with_department_period_and_face():
    (person,) = hik_api.parse_persons(page([SKETCH_PERSON]))

    assert (person.code, person.person_id) == ("E0000012", "3f2a")
    assert (person.last_name, person.first_name) == ("Коваленко", "Олена")
    assert (person.department_id, person.face) == ("dep-1", True)
    assert (person.has_validity, person.valid_until) == (True, date(2037, 12, 31))
    assert not person.validity_closed(date(2026, 10, 18))


def test_one_name_field_numeric_ids_and_no_period_fields():
    row = {"personId": 77, "personName": "Бойко Іван", "groupId": 5, "hasFace": False}

    (person,) = hik_api.parse_persons(page([row], key="records"))

    assert (person.code, person.person_id, person.department_id) == (None, "77", "5")
    assert (person.full_name, person.first_name, person.last_name) == ("Бойко Іван", "", "")
    assert person.face is False
    assert (person.has_validity, person.valid_until) == (None, None), "no period key: unknown"


def test_without_the_period_keys_the_real_reader_leaves_the_way_unknown():
    """Until «ХК-2b» confirms the key names, a missing key may be a name not
    guessed: the leaver waits `pending` («спосіб визначить проба»), never
    «Архів» or `failed` on a guess (the «ХК-1b» review)."""
    row = {
        key: value for key, value in SKETCH_PERSON.items() if key not in ("beginTime", "endTime")
    }

    (person,) = hik_api.parse_persons(page([row]))

    assert person.has_validity is None
    assert not hik_sync._way_known(person)
    (with_period,) = hik_api.parse_persons(page([SKETCH_PERSON]))
    assert hik_sync._way_known(with_period)


def test_an_end_of_yesterday_in_utc_reads_as_a_period_the_erp_closed():
    row = {**SKETCH_PERSON, "endTime": "2026-10-17T23:59:59Z"}

    (person,) = hik_api.parse_persons(page([row]))

    assert person.valid_until == date(2026, 10, 18), "02:59 in Kyiv"
    assert person.validity_taken(date(2026, 10, 18))
    assert not person.validity_closed(date(2026, 10, 18))


def test_an_end_that_is_not_a_day_is_unreadable_not_open():
    row = {**SKETCH_PERSON, "endTime": "назавжди"}

    (person,) = hik_api.parse_persons(page([row]))

    assert (person.has_validity, person.valid_until) == (True, None)
    assert person.validity_unreadable


def test_a_period_in_epoch_milliseconds_ends_on_its_kyiv_day():
    # 2026-10-17 22:30 UTC is already the 18th in Kyiv.
    ends = 1792276200 * 1000
    row = {**SKETCH_PERSON, "endTime": ends}

    (person,) = hik_api.parse_persons(page([row]))

    assert person.valid_until == date(2026, 10, 18)


def test_a_period_field_present_but_empty_is_present():
    row = {**SKETCH_PERSON, "endTime": None}
    row.pop("beginTime")

    (person,) = hik_api.parse_persons(page([row]))

    assert (person.has_validity, person.valid_until) == (True, None)
    assert not person.validity_unreadable, "an empty end is an open period"


def test_a_person_without_an_id_or_a_code_is_skipped():
    assert hik_api.parse_persons(page([{"personName": "Нікого"}])) == []


def test_an_unknown_shape_is_pending_with_the_keys_and_never_the_values():
    body = {"errorCode": "0", "data": {"pageNo": 1, "people": [{"name": "Коваленко"}]}}

    with pytest.raises(HikContractPending) as pending:
        hik_api.parse_persons(body)

    assert pending.value.operation == "list_persons: keys seen ['pageNo', 'people']"
    assert "Коваленко" not in str(pending.value)


def test_a_200_with_an_error_code_is_the_portals_refusal():
    body = {"errorCode": "OPEN000010", "success": False, "message": "parameter error"}

    with pytest.raises(HikRefused) as refused:
        hik_api.parse_persons(body)

    assert (refused.value.code, refused.value.message) == ("OPEN000010", "parameter error")


def test_the_key_set_is_logged_at_debug_and_no_value(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(
        hik_api, "logger", type("L", (), {"debug": lambda self, m, *a: lines.append(m % a)})()
    )

    hik_api.parse_persons(page([SKETCH_PERSON]))

    assert len(lines) == 1
    assert "personCode" in lines[0] and "endTime" in lines[0]
    assert "E0000012" not in lines[0] and "Коваленко" not in lines[0]


# ---- the departments and the levels --------------------------------------------


def test_a_departments_level_is_read_in_each_shape():
    rows = [
        {"groupId": "dep-1", "groupName": "Prometeya", "accessLevelId": "lvl-1"},
        {"groupId": "dep-2", "groupName": "Склад", "accessLevelList": [{"id": 9, "name": "Склад"}]},
        {"groupId": "dep-9", "groupName": "Архів", "accessLevelIds": []},
        {"groupId": "dep-5", "groupName": "Гості"},
    ]

    departments = hik_api.parse_departments(page(rows))

    assert departments == [
        PortalDepartment("dep-1", "Prometeya", "lvl-1", None, level_known=True),
        PortalDepartment("dep-2", "Склад", "9", "Склад", level_known=True),
        PortalDepartment("dep-9", "Архів", None, None, level_known=True),
        PortalDepartment("dep-5", "Гості", None, None, level_known=False),
    ]
    assert [d.carries_level for d in departments] == [True, True, False, False]


def test_the_access_levels_are_read():
    rows = [{"accessLevelId": "lvl-1", "accessLevelName": "Prometeya"}, {"id": 2, "name": "Двері"}]

    assert hik_api.parse_access_levels(page(rows)) == [
        HikCatalogItem("lvl-1", "Prometeya"),
        HikCatalogItem("2", "Двері"),
    ]


# ---- the pages -----------------------------------------------------------------------


def full_page(count: int = hik_api.PAGE_SIZE) -> list[dict]:
    return [{"personId": f"p-{n}"} for n in range(count)]


def test_the_total_says_whether_another_page_follows():
    assert hik_api.next_page(page(full_page(), total=150), 1) == 2
    assert hik_api.next_page(page(full_page(50), total=150), 2) is None


def test_without_a_total_a_short_page_is_the_last():
    assert hik_api.next_page(page(full_page()), 1) == 2
    assert hik_api.next_page(page(full_page(3)), 2) is None
    assert hik_api.next_page({"data": {"list": full_page(), "hasNextPage": False}}, 1) is None


def test_a_portal_that_pages_by_less_than_asked_is_pending_not_skipped():
    """A total of 150 answered 50 at a time: the next pageNo at our size would skip 50."""
    with pytest.raises(HikContractPending) as pending:
        hik_api.next_page(page(full_page(50), total=150), 1)
    assert pending.value.operation.startswith("list_persons: pages of 50")


def test_a_paging_loop_stops_as_pending():
    with pytest.raises(HikContractPending, match="more than"):
        hik_api.next_page(page(full_page()), hik_api.MAX_PAGES)


async def test_the_gateway_reads_every_page_at_the_area_domain(transport):
    first = [{**SKETCH_PERSON, "personId": f"p-{n}", "personCode": None} for n in range(100)]
    fake = transport(
        (200, token_body()),
        (200, page(first, total=101)),
        (200, page([SKETCH_PERSON], total=101)),
    )

    persons = await gateway().list_persons()

    assert len(persons) == 101
    calls = fake.requests[1:]
    assert [c["url"] for c in calls] == [f"{AREA}{hik_api.PERSONS_PATH}"] * 2
    assert [c["json"]["pageNo"] for c in calls] == [1, 2]


async def test_a_refused_path_is_one_request_and_never_a_guessed_variant(transport):
    fake = transport((200, token_body()), (404, {"message": "Not Found"}))

    with pytest.raises(HikRefused) as refused:
        await gateway().list_departments()

    assert refused.value.code == 404
    assert [c["url"] for c in fake.requests] == [
        f"{BASE}{hik_api.TOKEN_PATH}",
        f"{AREA}{hik_api.DEPARTMENTS_PATH}",
    ]


async def test_a_portal_sentence_inside_a_200_is_scrubbed(transport):
    transport(
        (200, token_body()),
        (200, {"errorCode": "OPEN000002", "message": "token tok-1 is not allowed here"}),
    )

    with pytest.raises(HikRefused) as refused:
        await gateway().list_access_levels()

    assert "tok-1" not in refused.value.message


# ---- the probe -------------------------------------------------------------------------

PROBE = Path(__file__).resolve().parents[2] / "scripts" / "hik_probe.py"


def load_probe():
    if not PROBE.exists():
        pytest.skip("scripts/ is not beside Backend/ here (the image carries Backend only)")
    spec = importlib.util.spec_from_file_location("hik_probe", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_the_probe_reads_everything_and_says_it_in_safe_lines(transport, capsys):
    probe = load_probe()
    departments = [
        {"groupId": "dep-1", "groupName": "Prometeya", "accessLevelId": "lvl-1"},
        {"groupId": "dep-9", "groupName": "Архів", "accessLevelIds": []},
    ]
    fake = transport(
        (200, token_body()),
        (200, page(departments)),
        (200, page([{"accessLevelId": "lvl-1", "accessLevelName": "Prometeya"}])),
        (200, page([SKETCH_PERSON, {"personId": "p-2", "personName": "Гість"}])),
    )

    code = await probe.probe(gateway())

    out = capsys.readouterr().out
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith(f"token: ok, areaDomain: {AREA}, expires in 6 d 23 h")
    assert "departments: 2, 1 carry an access level" in lines
    assert "  dep-1 · Prometeya · level: lvl-1" in lines
    assert "  dep-9 · Архів · level: none" in lines
    assert "persons: 2; validity fields on 1, a department on 1" in lines
    assert (
        "  E0000012 · Коваленко Олена · face: yes · department: dep-1 (Prometeya) · "
        "validity: present, ends 2037-12-31"
    ) in lines
    assert (
        "  keys: answer ['data', 'errorCode', 'success'], data ['list'], first row "
        "['beginTime', 'endTime', 'faceUrl', 'firstName', 'groupId', 'lastName', "
        "'personCode', 'personId']"
    ) in lines
    assert "  keys: answer ['data', 'errorCode', 'success'], data ['list'], first row " in out
    key_lines = [line for line in lines if line.startswith("  keys:")]
    assert len(key_lines) == 3, "one per list"
    for value in ("Коваленко", "E0000012", "dep-1", "2037"):
        assert not [line for line in key_lines if value in line], "keys only, never a value"
    assert lines[-2].startswith("access events: path unknown")
    for secret in ("tok-1", "app-key-test", "secret-key-test"):
        assert secret not in out
    assert len(fake.requests) == 4, "the token and three reads; no events call, no write"
    assert all(request["method"] == "POST" for request in fake.requests)
    assert not [r for r in fake.requests if "add" in r["url"] or "assign" in r["url"]]


async def test_the_probe_goes_on_past_an_unknown_path_and_exits_non_zero(transport, capsys):
    probe = load_probe()
    transport(
        (200, token_body()),
        (404, {"message": "Not Found"}),
        (200, page([{"id": 2, "name": "Двері"}])),
        (200, {"errorCode": "0", "data": {"people": []}}),
    )

    code = await probe.probe(gateway())

    out = capsys.readouterr().out
    assert code == 1
    assert "path unknown: list_departments (404: Not Found)" in out
    assert "access levels: 1" in out
    assert "shape unknown: list_persons: keys seen ['people']" in out
    assert out.splitlines()[-1] == "elapsed: 0.0 s; failed steps: 2" or "failed steps: 2" in out


async def test_the_probe_waits_for_a_run_that_holds_the_lock(transport, capsys):
    probe = load_probe()
    await redis_client.set(hik_sync.LOCK_KEY, "a-run")
    fake = transport()

    code = await probe.probe(gateway())

    assert code == 3
    assert capsys.readouterr().out.splitlines() == ["звірка виконується - спробуйте пізніше"]
    assert fake.requests == []
    assert await redis_client.get(hik_sync.LOCK_KEY) == "a-run", "never frees a run's lock"


async def test_the_probe_holds_the_lock_and_frees_it(transport, capsys):
    probe = load_probe()
    transport(
        (200, token_body()),
        (200, page([])),
        (200, page([])),
        (200, page([])),
    )

    assert await probe.probe(gateway()) == 0
    assert await redis_client.get(hik_sync.LOCK_KEY) is None


async def test_a_key_refused_mid_probe_is_a_sentence_not_a_traceback(transport, capsys):
    probe = load_probe()
    transport(
        (200, token_body()),
        (401, {"message": "token expired"}),
        (401, {"message": "appKey refused"}),
        (200, token_body()),
        (200, page([{"accessLevelId": "lvl-1", "accessLevelName": "Prometeya"}])),
        (200, page([])),
    )

    code = await probe.probe(gateway())

    out = capsys.readouterr().out
    assert code == 1
    assert "token refused: list_departments (appKey refused)" in out
    assert "access levels: 1" in out
    assert "failed steps: 1" in out
