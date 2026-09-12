"""«К-N14»: the ElevenLabs character quota — the cache, fail-open to unknown, the thresholds.

Nothing here reaches api.elevenlabs.io. An autouse fixture replaces the shared
HTTP client with one that refuses every request, and the tests that need an
answer install their own; the Redis cache is an in-memory stand-in, so a test
cannot find a figure some earlier run left behind.
"""

import json

import httpx
import pytest

import services.audio_pipeline as ap

URL = "/api/v1/audio/quota"
ANSWER = {
    "tier": "creator",
    "character_count": 12_400,
    "character_limit": 100_000,
    "next_character_count_reset_unix": 1790812800,
}


class Response:
    def __init__(self, status_code: int = 200, payload: object = None):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(str(self.status_code), request=None, response=None)  # type: ignore[arg-type]


class Client:
    def __init__(self, response: Response | None = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[dict] = []

    async def get(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.error is not None:
            raise self.error
        return self.response


class FakeRedis:
    def __init__(self, broken: bool = False):
        self.broken = broken
        self.store: dict[str, str] = {}
        self.ttl: dict[str, int | None] = {}

    async def get(self, key):
        if self.broken:
            raise ConnectionError("redis is down")
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        if self.broken:
            raise ConnectionError("redis is down")
        self.store[key] = value
        self.ttl[key] = ex


def _use_cache(monkeypatch, fake: FakeRedis) -> FakeRedis:
    async def get_str(key):
        return await fake.get(key)

    monkeypatch.setattr(ap, "redis_client", fake)
    monkeypatch.setattr(ap, "redis_get_str", get_str)
    return fake


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Every request refused unless the test says otherwise, and a key present."""
    refusing = Client(error=RuntimeError("the test suite does not reach ElevenLabs"))
    monkeypatch.setattr(ap.http, "get_client", lambda: refusing)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    return refusing


@pytest.fixture
def cache(monkeypatch):
    return _use_cache(monkeypatch, FakeRedis())


@pytest.fixture
def answering(monkeypatch):
    def _install(response: Response | None = None, error: Exception | None = None) -> Client:
        client = Client(response, error)
        monkeypatch.setattr(ap.http, "get_client", lambda: client)
        return client

    return _install


async def test_the_figure_is_read_from_the_subscription_and_cached_five_minutes(cache, answering):
    client = answering(Response(200, ANSWER))

    quota = await ap.subscription()

    assert quota == {
        "character_count": 12_400,
        "character_limit": 100_000,
        "next_character_count_reset_unix": 1790812800,
    }
    assert client.calls[0]["url"] == "https://api.elevenlabs.io/v1/user/subscription"
    assert client.calls[0]["headers"] == {"xi-api-key": "test-key"}
    assert json.loads(cache.store["elevenlabs:quota"]) == quota
    assert cache.ttl["elevenlabs:quota"] == 300


async def test_a_cached_figure_is_not_asked_for_again(cache, answering):
    client = answering(Response(200, ANSWER))

    first = await ap.subscription()
    second = await ap.subscription()

    assert first == second
    assert len(client.calls) == 1


async def test_elevenlabs_down_is_unknown_and_nothing_is_cached(cache, answering):
    answering(error=httpx.ConnectError("no route to host"))

    assert await ap.subscription() is None
    assert cache.store == {}


async def test_a_refused_key_is_unknown(cache, answering):
    answering(Response(401, {"detail": "invalid_api_key"}))

    assert await ap.subscription() is None
    assert cache.store == {}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"character_count": 5},
        {"character_count": 5, "character_limit": 0},
        {"character_count": -1, "character_limit": 100},
        {"character_count": True, "character_limit": 100},
        {"character_count": "5", "character_limit": 100},
        ["not", "an", "object"],
    ],
)
async def test_an_answer_without_the_figures_is_unknown_not_invented(cache, answering, payload):
    answering(Response(200, payload))

    assert await ap.subscription() is None
    assert cache.store == {}


async def test_a_missing_reset_date_does_not_hide_the_figures(cache, answering):
    answering(Response(200, {"character_count": 10, "character_limit": 100}))

    quota = await ap.subscription()

    assert quota is not None
    assert quota["next_character_count_reset_unix"] is None


async def test_without_a_key_nothing_is_asked(cache, answering, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    client = answering(Response(200, ANSWER))

    assert await ap.subscription() is None
    assert client.calls == []


async def test_redis_down_still_answers_with_a_fresh_figure(monkeypatch, answering):
    _use_cache(monkeypatch, FakeRedis(broken=True))
    client = answering(Response(200, ANSWER))

    quota = await ap.subscription()

    assert quota is not None and quota["character_count"] == 12_400
    assert len(client.calls) == 1


async def test_a_corrupt_cache_entry_is_asked_again(cache, answering):
    cache.store["elevenlabs:quota"] = "not json at all"
    client = answering(Response(200, ANSWER))

    assert (await ap.subscription())["character_count"] == 12_400  # type: ignore[index]
    assert len(client.calls) == 1


@pytest.mark.parametrize(
    "used, expected",
    [
        (0, "ok"),
        (79.9, "ok"),
        (80, "warning"),
        (94.9, "warning"),
        (95, "critical"),
        (100, "critical"),
    ],
)
def test_amber_from_80_percent_used_and_red_from_95(used, expected):
    assert ap.quota_level(used) == expected


def test_the_used_share_is_count_over_limit():
    quota: ap.Quota = {
        "character_count": 12_400,
        "character_limit": 100_000,
        "next_character_count_reset_unix": None,
    }
    assert ap.quota_used_percent(quota) == 12.4


# --- the route -----------------------------------------------------------------


@pytest.mark.db
async def test_the_route_is_manage_system_only(client, make_worker, auth_cookie, cache):
    foreman = await make_worker(role="sub_admin")

    refused = await client.get(URL, headers=auth_cookie(foreman))

    assert refused.status_code == 403, refused.text


@pytest.mark.db
async def test_without_a_key_the_route_says_not_configured(
    client, make_worker, auth_cookie, cache, monkeypatch
):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    boss = await make_worker(role="super_admin", tg_chat_id="6300014")

    answer = await client.get(URL, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    assert answer.json()["data"] == {"configured": False, "known": False}


@pytest.mark.db
async def test_elevenlabs_silent_is_an_ordinary_unknown_not_an_error(
    client, make_worker, auth_cookie, cache
):
    # `no_network` refuses the request: exactly an unreachable ElevenLabs.
    boss = await make_worker(role="super_admin", tg_chat_id="6300015")

    answer = await client.get(URL, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    assert answer.json()["data"] == {"configured": True, "known": False}


@pytest.mark.db
async def test_the_route_carries_the_figure_and_its_verdict(
    client, make_worker, auth_cookie, cache, answering
):
    answering(Response(200, {**ANSWER, "character_count": 95_000}))
    boss = await make_worker(role="super_admin", tg_chat_id="6300016")

    answer = await client.get(URL, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["known"] is True
    assert data["character_count"] == 95_000
    assert data["used_percent"] == 95.0
    assert data["level"] == "critical"
