"""The real gateway's plumbing over a fake transport («ХК-1», `services/hik_gateway.py`).

`own_transport`: the shared httpx client is replaced by a recorder, so nothing
leaves the machine, and the suite-wide `no_outbound_hik` steps aside for the
real `gateway_factory`. The hosts below end in `.invalid`, a name that by
standard never resolves: should the replacement ever slip, the call fails at DNS
instead of reaching the cloud that opens the plant's door.

What is pinned here is what «ХК-2b» must not break when it fills `hik_api.py` in:
the token call and its cache, the domain and the header every later call takes,
the retry rules, the spacing, quarantine first, nothing sent for an operation
whose contract is still pending, and no body ever written to the log.
"""

import json
import time
from datetime import date

import httpx
import pytest

from core.quarantine import QuarantineRefusalError
from core.redis_client import redis_client
from services import hik_api, hik_gateway, hik_settings, hik_sync
from services.hik_gateway import (
    HikAuthError,
    HikContractPending,
    HikOutage,
    HikRefused,
    HikUncertain,
    HttpHikGateway,
)
from services.hik_types import UNCERTAIN_WRITE

pytestmark = pytest.mark.own_transport

BASE = "https://hik.invalid"
AREA = "https://area.invalid"
APP_KEY = "app-key-test"
SECRET_KEY = "secret-key-never-logged"


def token_body(token: str = "tok-1", *, area: str | None = AREA, expire=None) -> dict:  # noqa: S107 — a fake token in a fake answer
    data = {"accessToken": token, "expireTime": expire or int(time.time()) + 7200}
    if area is not None:
        data["areaDomain"] = area
    return {"errorCode": "0", "data": data}


class FakeTransport:
    """Answers each request with the next prepared reply and records it.

    A reply is `(status, body)` or an exception instance to raise.
    """

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests: list[dict] = []

    async def request(self, method, url, *, json=None, params=None, headers=None):
        self.requests.append(
            {"method": method, "url": url, "json": json, "params": params, "headers": headers}
        )
        reply = self.replies.pop(0) if self.replies else (200, {})
        if isinstance(reply, Exception):
            raise reply
        status, body = reply
        return httpx.Response(status, json=body, request=httpx.Request(method, url))


class Clock:
    """`hik_gateway._monotonic` and `_sleep` together: time passes only by sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class Log:
    """Every line the gateway would have logged, formatted."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def _record(self, message, *args, **_kwargs) -> None:
        self.lines.append(message % args if args else message)

    warning = error = info = exception = _record


@pytest.fixture(autouse=True)
async def no_cached_token():
    await redis_client.delete(hik_gateway.TOKEN_KEY)
    yield
    await redis_client.delete(hik_gateway.TOKEN_KEY)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(hik_gateway, "_monotonic", clock.monotonic)
    monkeypatch.setattr(hik_gateway, "_sleep", clock.sleep)
    return clock


@pytest.fixture
def log(monkeypatch):
    log = Log()
    monkeypatch.setattr(hik_gateway, "logger", log)
    return log


@pytest.fixture
def transport(monkeypatch, clock):
    def install(*replies) -> FakeTransport:
        fake = FakeTransport(*replies)
        monkeypatch.setattr(hik_gateway.http, "get_client", lambda: fake)
        return fake

    return install


def gateway() -> HttpHikGateway:
    return HttpHikGateway(APP_KEY, SECRET_KEY, BASE)


def probe() -> hik_api.ApiCall:
    return hik_api.ApiCall("GET", "/probe", params={"page": 1})


# ---- the token -----------------------------------------------------------------


def test_the_token_call_is_the_documented_shape():
    call = hik_api.token_call(APP_KEY, SECRET_KEY)
    assert call == hik_api.ApiCall(
        "POST",
        "/api/hccgw/platform/v1/token/get",
        json={"appKey": APP_KEY, "secretKey": SECRET_KEY},
    )


async def test_a_call_goes_to_the_area_domain_with_the_token_header(transport):
    fake = transport((200, token_body()), (200, {"errorCode": "0", "data": {"ok": True}}))

    body = await gateway()._call(probe)

    assert body == {"errorCode": "0", "data": {"ok": True}}
    token_request, call_request = fake.requests
    assert token_request["method"] == "POST"
    assert token_request["url"] == f"{BASE}{hik_api.TOKEN_PATH}"
    assert token_request["json"] == {"appKey": APP_KEY, "secretKey": SECRET_KEY}
    assert call_request["url"] == f"{AREA}/probe"
    assert call_request["headers"] == {"Token": "tok-1"}
    assert call_request["params"] == {"page": 1}


async def test_without_an_area_domain_the_base_answers(transport):
    fake = transport((200, token_body(area=None)), (200, {}))

    await gateway()._call(probe)

    assert fake.requests[1]["url"] == f"{BASE}/probe"


async def test_the_token_is_cached_in_redis_until_shortly_before_it_expires(transport):
    fake = transport((200, token_body(expire=int(time.time()) + 7200)), (200, {}), (200, {}))

    await gateway()._call(probe)
    await gateway()._call(probe)

    assert [r["url"] for r in fake.requests].count(f"{BASE}{hik_api.TOKEN_PATH}") == 1
    stored = json.loads(await redis_client.get(hik_gateway.TOKEN_KEY))
    assert stored == {"token": "tok-1", "domain": AREA}
    ttl = await redis_client.ttl(hik_gateway.TOKEN_KEY)
    assert 7200 - 600 - 60 <= ttl <= 7200 - 600


async def test_a_broken_cache_entry_is_dropped_and_fetched_again(transport):
    await redis_client.set(hik_gateway.TOKEN_KEY, "not json", ex=60)
    fake = transport((200, token_body()), (200, {}))

    await gateway()._call(probe)

    assert fake.requests[0]["url"] == f"{BASE}{hik_api.TOKEN_PATH}"


async def test_refused_keys_are_an_auth_error(transport):
    transport((401, {"errorCode": "OPEN000001", "message": "appKey invalid"}))

    with pytest.raises(HikAuthError, match="appKey invalid"):
        await gateway()._call(probe)


async def test_an_answer_without_a_token_is_an_auth_error(transport):
    transport((200, {"errorCode": "OPEN000002", "message": "secretKey mismatch"}))

    with pytest.raises(HikAuthError, match="secretKey mismatch"):
        await gateway()._call(probe)


async def test_a_401_on_a_call_fetches_the_token_once_more(transport):
    fake = transport(
        (200, token_body("tok-old")),
        (401, {"message": "token expired"}),
        (200, token_body("tok-new")),
        (200, {"data": "fine"}),
    )

    body = await gateway()._call(probe)

    assert body == {"data": "fine"}
    assert fake.requests[-1]["headers"] == {"Token": "tok-new"}


async def test_a_second_401_is_an_auth_error(transport):
    transport(
        (200, token_body("tok-old")),
        (401, {"message": "token expired"}),
        (200, token_body("tok-new")),
        (401, {"message": "token expired"}),
    )

    with pytest.raises(HikAuthError):
        await gateway()._call(probe)


async def test_check_keys_fetches_a_fresh_token_and_leaves_the_shared_one_alone(transport):
    """A run holding the cached token is never cut off by «Перевірити ключ»."""
    await redis_client.set(hik_gateway.TOKEN_KEY, json.dumps({"token": "t", "domain": AREA}))
    fake = transport((200, token_body("tok-fresh")))

    await gateway().check_keys()

    assert len(fake.requests) == 1
    assert json.loads(await redis_client.get(hik_gateway.TOKEN_KEY))["token"] == "t"


async def test_check_keys_caches_its_token_only_where_none_was(transport):
    fake = transport((200, token_body("tok-fresh")))

    await gateway().check_keys()

    assert len(fake.requests) == 1
    assert json.loads(await redis_client.get(hik_gateway.TOKEN_KEY))["token"] == "tok-fresh"


async def test_a_key_straddling_the_cut_is_scrubbed_before_it(transport):
    """Cut first, the key's prefix would survive at the boundary (the «ХК-1b» review)."""
    sentence = "x" * 290 + SECRET_KEY + " is unknown"
    transport((200, token_body()), (400, {"message": sentence}))

    with pytest.raises(HikRefused) as refused:
        await gateway()._call(probe)

    message = refused.value.message
    assert message == ("x" * 290 + "*** is unknown")[: hik_api.MESSAGE_WIDTH]
    assert "secret" not in message


# ---- retries ------------------------------------------------------------------------


async def test_a_429_is_tried_again(transport, clock):
    fake = transport((200, token_body()), (429, {}), (200, {"data": 1}))

    assert await gateway()._call(probe) == {"data": 1}
    assert len(fake.requests) == 3
    assert any(1.0 <= s <= 1.3 for s in clock.sleeps), "the first backoff, with its jitter"


async def test_a_5xx_three_times_is_an_outage(transport):
    fake = transport((200, token_body()), (502, {}), (503, {}), (500, {}))

    with pytest.raises(HikOutage):
        await gateway()._call(probe)
    assert len(fake.requests) == 4


async def test_a_network_failure_three_times_is_an_outage(transport):
    fake = transport(
        (200, token_body()),
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
    )

    with pytest.raises(HikOutage):
        await gateway()._call(probe)
    assert len(fake.requests) == 4


async def test_a_4xx_is_refused_at_once_with_the_portals_sentence(transport):
    fake = transport((200, token_body()), (400, {"message": "Person ID already exists"}))

    with pytest.raises(HikRefused) as refused:
        await gateway()._call(probe)
    assert (refused.value.code, refused.value.message) == (400, "Person ID already exists")
    assert len(fake.requests) == 2


async def test_at_most_three_requests_a_second(transport, clock):
    transport((200, token_body()), (200, {}), (200, {}), (200, {}))
    gw = gateway()

    for _ in range(3):
        await gw._call(probe)

    spacing = [s for s in clock.sleeps if s > 0]
    assert len(spacing) == 3, "every request after the first waits its turn"
    assert all(abs(s - 1 / 3) < 1e-9 for s in spacing)


# ---- what is never sent -----------------------------------------------------------


@pytest.mark.parametrize(
    "operation",
    [
        lambda gw, ref: gw.add_person("E0000001", "Тарас", "Шевченко", "Шевченко Тарас", "dep-1"),
        lambda gw, ref: gw.rename_person(ref, "Тарас", "Шевченко", "Шевченко Тарас"),
        lambda gw, ref: gw.grant_access(ref, "lvl-1"),
        lambda gw, ref: gw.set_validity(ref, date(2026, 10, 17)),
        lambda gw, ref: gw.move_person(ref, "dep-9"),
        lambda gw, ref: gw.revoke_access(ref),
        lambda gw, ref: gw.upload_face(ref, b"\xff\xd8"),
        lambda gw, ref: gw.face_state(ref),
    ],
)
async def test_a_pending_operation_sends_nothing_not_even_the_token_call(transport, operation):
    fake = transport()

    with pytest.raises(HikContractPending):
        await operation(gateway(), hik_gateway.HikRef("E0000001", "p-1"))
    assert fake.requests == []


async def test_quarantine_refuses_before_anything_is_sent(transport, monkeypatch):
    fake = transport((200, token_body()), (200, {}))
    monkeypatch.setenv("QUARANTINE", "1")

    with pytest.raises(QuarantineRefusalError):
        await gateway()._call(probe)
    with pytest.raises(QuarantineRefusalError):
        await gateway().check_keys()
    assert fake.requests == []


async def test_no_body_reaches_the_log(transport, log):
    transport(
        (200, token_body()),
        (400, {"message": "Person ID already exists", "data": {"name": "Шевченко Тарас"}}),
    )

    with pytest.raises(HikRefused):
        await gateway()._call(probe)

    text = "\n".join(log.lines)
    assert "400" in text and "Person ID already exists" in text
    assert SECRET_KEY not in text
    assert "tok-1" not in text
    assert "Шевченко" not in text


async def test_the_keys_and_the_token_never_leave_in_a_portal_sentence(transport, log):
    """A portal that echoes the request back must not put the secret into the
    card, the journal or the log (amendment I, M-4)."""
    sentence = f"Bad request: appKey={APP_KEY} secretKey={SECRET_KEY} token=tok-1"
    transport((200, token_body()), (400, {"message": sentence}))

    with pytest.raises(HikRefused) as refused:
        await gateway()._call(probe)

    message = refused.value.message
    assert message == "Bad request: appKey=*** secretKey=*** token=***"
    text = "\n".join(log.lines)
    for secret in (APP_KEY, SECRET_KEY, "tok-1"):
        assert secret not in message
        assert secret not in text


async def test_a_refused_key_sentence_is_scrubbed_too(transport):
    transport((200, {"errorCode": "OPEN000001", "message": f"invalid {SECRET_KEY}"}))

    with pytest.raises(HikAuthError) as refused:
        await gateway().check_keys()

    assert SECRET_KEY not in str(refused.value)


# ---- a write whose answer never came (amendment I, M-2) ----------------------------


@pytest.mark.parametrize(
    "lost",
    [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("cut"), (502, {}), (500, {})],
    ids=["read-timeout", "cut-mid-answer", "502", "500"],
)
async def test_a_write_that_may_have_landed_is_never_sent_twice(transport, lost):
    fake = transport((200, token_body()), lost, (200, {}))

    with pytest.raises(HikUncertain) as uncertain:
        await gateway()._call(probe, write=True)

    assert uncertain.value.message == UNCERTAIN_WRITE
    assert len(fake.requests) == 2, "the token, and the write once"


async def test_a_write_that_never_left_is_tried_again(transport):
    fake = transport((200, token_body()), httpx.ConnectError("down"), (200, {"data": 1}))

    assert await gateway()._call(probe, write=True) == {"data": 1}
    assert len(fake.requests) == 3


async def test_a_read_that_timed_out_is_tried_again(transport):
    fake = transport((200, token_body()), httpx.ReadTimeout("slow"), (200, {"data": 1}))

    assert await gateway()._call(probe) == {"data": 1}
    assert len(fake.requests) == 3


# ---- the contract module --------------------------------------------------------


def test_every_operation_not_yet_read_from_the_guide_raises_by_its_name():
    ref = ("E0000001", "p-1")
    attempts = {
        "add_person": [
            lambda: hik_api.add_person_call(
                "E0000001", "Тарас", "Шевченко", "Шевченко Тарас", None
            ),
            lambda: hik_api.parse_added_person({}, "E0000001"),
        ],
        "rename_person": [
            lambda: hik_api.rename_person_call(*ref, "Тарас", "Шевченко", "Шевченко Тарас")
        ],
        "grant_access": [lambda: hik_api.grant_access_call(*ref, "lvl-1")],
        "set_validity": [lambda: hik_api.set_validity_call(*ref, None)],
        "move_person": [lambda: hik_api.move_person_call(*ref, "dep-9")],
        "revoke_access": [lambda: hik_api.revoke_access_call(*ref)],
        "upload_face": [lambda: hik_api.upload_face_call(*ref, b"")],
        "face_state": [
            lambda: hik_api.face_state_call(*ref),
            lambda: hik_api.parse_face_state({}),
        ],
    }
    assert tuple(attempts) == hik_api.PENDING_OPERATIONS
    for operation, calls in attempts.items():
        for call in calls:
            with pytest.raises(HikContractPending) as pending:
                call()
            assert pending.value.operation == operation
            assert str(pending.value) == f"Контракт API ще не підключено: {operation}"


async def test_a_portal_with_no_period_answers_so_without_a_request(transport, monkeypatch):
    """`set_validity_call` answering None means the API has no effective period:
    the gateway says False and the reconciler tries the next way (amendment D)."""
    fake = transport()
    monkeypatch.setattr(hik_api, "set_validity_call", lambda code, person_id, ends_on: None)

    taken = await gateway().set_validity(hik_gateway.HikRef("E0000001", "p-1"), date(2026, 10, 17))

    assert taken is False
    assert fake.requests == []


@pytest.mark.parametrize(
    ("expire_time", "ttl"),
    [
        (7200, 7200 - 600),  # a lifetime in seconds
        (None, hik_api.FALLBACK_TTL_SECONDS),
        ("soon", hik_api.FALLBACK_TTL_SECONDS),
        (-5, hik_api.FALLBACK_TTL_SECONDS),
        (30, hik_api.MIN_TTL_SECONDS),
        (30 * 24 * 3600, hik_api.MAX_TTL_SECONDS),
    ],
)
def test_token_ttl_reads_the_expiry_by_magnitude(expire_time, ttl):
    assert hik_api.token_ttl(expire_time, now_epoch=1000.0) == pytest.approx(ttl, abs=1)


def test_token_ttl_reads_epoch_seconds():
    now = 1_760_000_000.0
    assert hik_api.token_ttl(now + 7200, now_epoch=now) == 7200 - 600
    assert hik_api.token_ttl((now + 7200) * 1000, now_epoch=now) == 7200 - 600
    assert hik_api.token_ttl(now - 10, now_epoch=now) == hik_api.FALLBACK_TTL_SECONDS


@pytest.mark.parametrize(
    ("area", "expected"),
    [
        ("isgp.hikcentralconnect.invalid", "https://isgp.hikcentralconnect.invalid"),
        ("https://area.invalid/", "https://area.invalid"),
        (None, BASE),
        ("", BASE),
    ],
)
def test_the_domain_every_later_call_goes_to(area, expected):
    assert hik_api.domain_url(area, BASE + "/") == expected


@pytest.mark.parametrize("area", ["http://area.invalid", "ftp://area.invalid"])
def test_a_domain_without_https_is_refused(area):
    with pytest.raises(HikRefused) as refused:
        hik_api.domain_url(area, BASE + "/")
    assert refused.value.message == hik_api.NOT_HTTPS


async def test_a_token_naming_an_http_domain_is_never_sent_there(transport):
    """Every call after the token carries it in a header; over http that is the
    token on the wire in clear (amendment I, the lows)."""
    fake = transport((200, token_body(area="http://area.invalid")), (200, {}))

    with pytest.raises(HikRefused) as refused:
        await gateway()._call(probe)

    assert refused.value.message == hik_api.NOT_HTTPS
    assert [r["url"] for r in fake.requests] == [fake.requests[0]["url"]]
    assert fake.requests[0]["url"].startswith(BASE)


def test_the_portals_sentence_is_read_and_cut_to_the_column():
    assert hik_api.portal_message({"msg": " Busy "}) == "Busy"
    assert hik_api.portal_message({"errorCode": "EVZ20002"}) == "код EVZ20002"
    assert hik_api.portal_message({"errorCode": "0"}) is None
    assert hik_api.portal_message(None) is None
    assert len(hik_api.portal_message({"message": "x" * 500})) == 500, "cut after the scrub"


# ---- the factory --------------------------------------------------------------------


def test_the_factory_needs_both_keys(monkeypatch):
    monkeypatch.delenv(hik_settings.APP_KEY_ENV, raising=False)
    monkeypatch.delenv(hik_settings.SECRET_KEY_ENV, raising=False)
    assert hik_sync.gateway_factory() is None
    monkeypatch.setenv(hik_settings.APP_KEY_ENV, APP_KEY)
    assert hik_sync.gateway_factory() is None
    assert hik_settings.keys_configured() is False


def test_the_factory_builds_the_real_gateway_on_the_default_base(monkeypatch):
    monkeypatch.setenv(hik_settings.APP_KEY_ENV, APP_KEY)
    monkeypatch.setenv(hik_settings.SECRET_KEY_ENV, SECRET_KEY)
    monkeypatch.delenv(hik_settings.BASE_ENV, raising=False)

    built = hik_sync.gateway_factory()

    assert isinstance(built, HttpHikGateway)
    assert built._base == hik_api.DEFAULT_BASE
    assert hik_settings.keys_configured() is True

    monkeypatch.setenv(hik_settings.BASE_ENV, BASE + "/")
    assert hik_sync.gateway_factory()._base == BASE
