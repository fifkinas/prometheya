"""Where the door's events come from when the ERP asks for them («ХК-6», decision D10).

A Protocol of its own, beside `hik_gateway.HikGateway` rather than inside it:
«ХК-2a» rewrites the gateway in parallel, and two batches editing one Protocol
is a certain merge conflict. The vocabulary is two calls -- read the events of
a period, and register the webhook -- and both are read-only towards the
door: nothing here opens, closes or changes anything at the terminal.

  * `HikDoorEventSource` -- the real one. Until the developer guide is read,
    every method raises `HikContractPending` by its operation's name, so the
    poll job stops on it with one line a day and never reaches a host.
  * `FakeDoorEventSource` -- the suite's: records handed in, records handed
    back, the registrations written down.

`source_factory()` is what the poll job calls; the suite's autouse
`no_outbound_hik` replaces it, as it replaces `hik_sync.gateway_factory`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from services import hik_settings
from services.hik_types import HikContractPending

# The operation names the pending refusal carries -- what the card reads.
LIST_EVENTS = "list_events"
REGISTER_WEBHOOK = "register_webhook"


class DoorEventSource(Protocol):
    """Everything the ERP may ask the portal about the door's events."""

    async def list_events(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        """The raw records of the period, as the portal sends them."""
        ...

    async def register_webhook(self, url: str, secret: str) -> None:
        """Tell the portal where to push the events, and the secret it signs with."""
        ...


class HikDoorEventSource:
    """The portal's event side: pending until «ХК-2a» reads the guide."""

    def __init__(self, app_key: str, secret_key: str) -> None:
        # Kept for the day the contract is filled in; never logged.
        self._app_key = app_key
        self._secret_key = secret_key

    async def list_events(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        raise HikContractPending(LIST_EVENTS)

    async def register_webhook(self, url: str, secret: str) -> None:
        raise HikContractPending(REGISTER_WEBHOOK)


@dataclass
class FakeDoorEventSource:
    """An in-memory portal for the suite: the records it will answer with."""

    records: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[datetime, datetime]] = field(default_factory=list)
    registered: list[tuple[str, str]] = field(default_factory=list)
    fail_with: Exception | None = None

    async def list_events(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        self.calls.append((since, until))
        if self.fail_with is not None:
            raise self.fail_with
        return list(self.records)

    async def register_webhook(self, url: str, secret: str) -> None:
        self.registered.append((url, secret))


def source_factory() -> DoorEventSource | None:
    """The real source from the environment, or None without both keys.

    Read at call time, like `hik_sync.gateway_factory`.
    """
    app_key = os.getenv(hik_settings.APP_KEY_ENV, "").strip()
    secret_key = os.getenv(hik_settings.SECRET_KEY_ENV, "").strip()
    if not app_key or not secret_key:
        return None
    return HikDoorEventSource(app_key, secret_key)
