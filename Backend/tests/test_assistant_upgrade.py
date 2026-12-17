"""The daily look for a newer model and «Перевірити і перейти» («ПМ-3d», plan P-214 A4).

No test reaches api.anthropic.com or api.telegram.org: the Models API and the
Messages API are a scripted fake handed to `assistant.make_client`, the key is
a placeholder under `tmp_path`, and Telegram is captured at `notify_chats`.
"""

import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from sqlalchemy import select

from database.models import AdminActionLog, AssistantModel, AssistantUsageDay
from services import assistant, assistant_catalog, assistant_upgrade, telegram_service

PRICES = assistant_catalog.Prices(Decimal("3"), Decimal("15"), Decimal("3.75"), Decimal("0.3"))


def listed(model_id: str, name: str, **fields: Any) -> SimpleNamespace:
    return SimpleNamespace(
        id=model_id,
        display_name=name,
        created_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        lifecycle=fields.get("lifecycle", "active"),
        line=fields.get("line"),
        type="model",
    )


def answered(model: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Відкрийте «Склад».")],
        stop_reason=stop_reason,
        usage=SimpleNamespace(
            input_tokens=2000,
            output_tokens=100,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
        model=model,
    )


class FakeService:
    """`models.list()` and the two message calls, answering from a script."""

    def __init__(self, listing: list[Any], *replies: Any) -> None:
        self.listing = listing
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []
        self.listed = 0
        self.streamed = 0
        self.models = SimpleNamespace(list=self._list)
        self.messages = SimpleNamespace(create=self._create, stream=self._stream)
        self.beta = SimpleNamespace(
            messages=SimpleNamespace(create=self._create, stream=self._stream)
        )

    async def _items(self) -> AsyncIterator[Any]:
        for item in self.listing:
            yield item

    def _list(self) -> AsyncIterator[Any]:
        self.listed += 1
        return self._items()

    async def _create(self, **request: Any) -> Any:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    @contextlib.asynccontextmanager
    async def _stream(self, **request: Any) -> AsyncIterator[SimpleNamespace]:
        self.streamed += 1
        reply = await self._create(**request)

        async def final() -> Any:
            return reply

        yield SimpleNamespace(get_final_message=final)


@pytest.fixture
def service(tmp_path, monkeypatch):
    """Plant a placeholder key and install a scripted service; returns the setter."""
    path = tmp_path / "anthropic_api_key"
    path.write_text("test-placeholder\n", encoding="utf-8")
    monkeypatch.setattr(assistant, "KEY_FILE", path)

    def install(listing: list[Any], *replies: Any) -> FakeService:
        fake = FakeService(listing, *replies)

        def make(_key: str, timeout: Any = None) -> FakeService:
            return fake

        monkeypatch.setattr(assistant, "make_client", make)
        return fake

    return install


@pytest.fixture
def sent(monkeypatch) -> list[tuple[set, str]]:
    lines: list[tuple[set, str]] = []

    async def capture(chats, text, *args, **kwargs):
        lines.append((set(chats), text))

    monkeypatch.setattr(telegram_service, "notify_chats", capture)
    return lines


LISTING = [
    listed("claude-opus-5-5", "Claude Opus 5.5"),
    listed("claude-opus-6", "Claude Opus 6", line="opus"),
    listed("claude-opus-5", "Claude Opus 5"),
    listed("claude-sonnet-5-5-20260101", "Claude Sonnet 5.5 dated"),
    listed("claude-fable-6", "Claude Fable 6", lifecycle="deprecated"),
    listed("claude-haiku-6", "Claude Haiku 6"),
    listed("claude-sonnet-6", "Claude Sonnet 6", line="opus"),
    listed("claude-fable-5-3", ""),
]


def test_the_version_is_read_from_the_name_only():
    assert assistant_upgrade.version_of("claude-opus-5-5") == ("opus", (5, 5))
    assert assistant_upgrade.version_of("claude-opus-6") == ("opus", (6,))
    assert assistant_upgrade.version_of("claude-sonnet-5-5-20260101") is None
    assert assistant_upgrade.version_of("claude-haiku-5-5") is None
    assert assistant_upgrade.version_of("claude-opus-latest") is None
    assert (6,) > (5, 5) and (5, 5) > (5,)


async def test_the_daily_check_adds_only_newer_models_of_the_families(db, service):
    fake = service(LISTING)

    added = await assistant_upgrade.find_new_models(db, fake)

    assert [row.id for row in added] == ["claude-opus-6", "claude-fable-5-3"]
    opus = await db.get(AssistantModel, "claude-opus-6")
    assert (opus.family, opus.name, opus.is_current) == ("opus", "Opus 6", False)
    assert opus.price_input is None and opus.released_at is not None
    # No display name: the name is made from the model name.
    assert (await db.get(AssistantModel, "claude-fable-5-3")).name == "Fable 5.3"
    # The presets keep answering on the models they had.
    current = await assistant_catalog.current_models(db)
    assert {family: model.id for family, model in current.items()} == {
        "sonnet": "claude-sonnet-5-5",
        "opus": "claude-opus-5-5",
        "fable": "claude-fable-5-2",
    }
    # A second look adds nothing.
    assert await assistant_upgrade.find_new_models(db, service(LISTING)) == []


async def test_the_job_tells_the_programmer_once_per_new_model(
    client, db, make_worker, service, sent
):
    await make_worker("programmer", tg_chat_id="7100001")
    await make_worker("super_admin", tg_chat_id="7100002")
    fake = service([listed("claude-opus-6", "Claude Opus 6")])

    await assistant_upgrade.check_new_models()

    assert fake.listed == 1 and fake.requests == []
    assert len(sent) == 1
    chats, text = sent[0]
    assert "7100001" in chats and "7100002" not in chats
    assert "Opus 6" in text and "«Інженерні рішення»" in text
    # The next morning: nothing new, nothing sent.
    await assistant_upgrade.check_new_models()
    assert len(sent) == 1


async def test_the_job_without_a_key_asks_nothing(monkeypatch, tmp_path, sent):
    monkeypatch.setattr(assistant, "KEY_FILE", tmp_path / "absent")
    await assistant_upgrade.check_new_models()
    assert sent == []


async def test_the_job_reraises_after_logging(client, service, monkeypatch):
    """Invariant 22: `job_guard` must see the failure."""
    fake = service([])

    def broken() -> AsyncIterator[Any]:
        raise anthropic.APIConnectionError(request=httpx.Request("GET", "https://example.test"))

    fake.models = SimpleNamespace(list=broken)
    with pytest.raises(anthropic.APIConnectionError):
        await assistant_upgrade.check_new_models()


async def _found(db, service) -> None:
    await assistant_upgrade.find_new_models(db, service([listed("claude-opus-6", "Opus 6")]))
    await db.flush()


async def test_the_card_offers_the_new_model_with_the_current_prices(
    client, db, make_worker, auth_cookie, service
):
    admin = await make_worker("super_admin")
    await _found(db, service)

    card = (await client.get("/api/v1/assistant/settings", headers=auth_cookie(admin))).json()
    [candidate] = card["data"]["candidates"]
    assert candidate["id"] == "claude-opus-6"
    assert (candidate["name"], candidate["current"]) == ("Opus 6", "Opus 5.5")
    assert candidate["preset_name"] == "Інженерні рішення"
    # Prefilled from Opus 5.5, for the person to confirm or correct.
    assert candidate["prices"] == {
        "input": 4.0,
        "output": 20.0,
        "cache_write": 5.0,
        "cache_read": 0.2,
    }
    assert candidate["trial_error"] is None


async def test_an_answered_trial_moves_the_preset(client, db, make_worker, auth_cookie, service):
    admin = await make_worker("super_admin")
    await _found(db, service)
    fake = service([], answered("claude-opus-6"))
    body = {"input": 3, "output": 15, "cache_write": 3.75, "cache_read": 0.3}

    response = await client.post(
        "/api/v1/assistant/models/claude-opus-6/switch", json=body, headers=auth_cookie(admin)
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["switched"] is True
    assert result["message"] == "Набір «Інженерні рішення» тепер працює на Opus 6."
    # ONE trial, in the shape of a real question at the preset's level.
    [request] = fake.requests
    assert request["model"] == "claude-opus-6"
    assert request["output_config"] == {"effort": "xhigh"}
    assert request["max_tokens"] == 32000
    assert request["tools"] and request["system"]
    assert fake.streamed == 1
    current = await assistant_catalog.current_models(db)
    assert current["opus"].id == "claude-opus-6"
    assert current["opus"].prices == PRICES
    old = await db.get(AssistantModel, "claude-opus-5-5")
    assert old.is_current is False
    assert result["data"]["candidates"] == []
    line = (
        await db.execute(
            select(AdminActionLog.description).where(
                AdminActionLog.description.like("Асистент, набір%")
            )
        )
    ).scalar_one()
    assert line == "Асистент, набір «Інженерні рішення»: модель Opus 5.5 → Opus 6"
    # The trial is billed like an answer: 2 000 at $3 and 100 at $15.
    day = (await db.execute(select(AssistantUsageDay.cost_usd))).scalar_one()
    assert day == Decimal("0.0075")


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (answered("claude-opus-6", stop_reason="refusal"), "відмовилась"),
        (
            anthropic.NotFoundError(
                "model: claude-opus-6",
                response=httpx.Response(404, request=httpx.Request("POST", "https://example.test")),
                body=None,
            ),
            "(404)",
        ),
        (TimeoutError(), "не відповіла"),
        (
            anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.test")),
            "Немає зв'язку",
        ),
    ],
)
async def test_a_refused_trial_keeps_the_preset_and_says_why(
    client, db, make_worker, auth_cookie, service, reply, words
):
    admin = await make_worker("super_admin")
    await _found(db, service)
    service([], reply)
    body = {"input": 3, "output": 15, "cache_write": 3.75, "cache_read": 0.3}

    response = await client.post(
        "/api/v1/assistant/models/claude-opus-6/switch", json=body, headers=auth_cookie(admin)
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["switched"] is False
    assert words in result["message"]
    assert result["message"].endswith("Лишається Opus 5.5.")
    assert (await assistant_catalog.current_models(db))["opus"].id == "claude-opus-5-5"
    [candidate] = result["data"]["candidates"]
    assert candidate["trial_error"] == result["message"]
    # The confirmed prices stay for the next press.
    assert candidate["prices"]["input"] == 3.0


async def test_without_a_key_no_trial_is_sent_and_nothing_moves(
    client, db, make_worker, auth_cookie, service, monkeypatch, tmp_path
):
    admin = await make_worker("super_admin")
    await _found(db, service)
    monkeypatch.setattr(assistant, "KEY_FILE", tmp_path / "absent")
    body = {"input": 3, "output": 15, "cache_write": 3.75, "cache_read": 0.3}

    response = await client.post(
        "/api/v1/assistant/models/claude-opus-6/switch", json=body, headers=auth_cookie(admin)
    )

    assert response.json()["switched"] is False
    assert response.json()["message"].startswith("Немає ключа API")
    assert (await assistant_catalog.current_models(db))["opus"].id == "claude-opus-5-5"


@pytest.mark.parametrize(
    "body",
    [
        {"input": 0, "output": 15, "cache_write": 3.75, "cache_read": 0.3},
        {"input": 3, "output": -1, "cache_write": 3.75, "cache_read": 0.3},
        {"input": 3, "output": 15, "cache_write": -0.1, "cache_read": 0.3},
        {"input": 3, "output": 1500, "cache_write": 3.75, "cache_read": 0.3},
    ],
)
async def test_prices_out_of_range_are_refused_before_any_trial(
    client, db, make_worker, auth_cookie, service, body
):
    admin = await make_worker("super_admin")
    await _found(db, service)
    fake = service([])
    response = await client.post(
        "/api/v1/assistant/models/claude-opus-6/switch", json=body, headers=auth_cookie(admin)
    )
    assert response.status_code == 422
    assert response.json()["detail"] == assistant_upgrade.BAD_PRICES
    assert fake.requests == []


async def test_the_switch_is_for_the_cards_right_only(client, db, make_worker, auth_cookie):
    lead = await make_worker("sub_admin", granted_permissions=["use_assistant"])
    body = {"input": 3, "output": 15, "cache_write": 3.75, "cache_read": 0.3}
    response = await client.post(
        "/api/v1/assistant/models/claude-opus-6/switch", json=body, headers=auth_cookie(lead)
    )
    assert response.status_code == 403


async def test_an_unknown_or_current_model_is_not_switched_to(
    client, db, make_worker, auth_cookie, service
):
    admin = await make_worker("super_admin")
    fake = service([])
    body = {"input": 3, "output": 15, "cache_write": 3.75, "cache_read": 0.3}
    headers = auth_cookie(admin)
    missing = await client.post(
        "/api/v1/assistant/models/claude-opus-9/switch", json=body, headers=headers
    )
    current = await client.post(
        "/api/v1/assistant/models/claude-opus-5-5/switch", json=body, headers=headers
    )
    assert missing.status_code == 404
    assert current.status_code == 409
    assert fake.requests == []
