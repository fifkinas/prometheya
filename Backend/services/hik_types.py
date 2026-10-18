"""The words both halves of the Hik-Connect client share: four values and five failures («ХК-1»).

A module of their own because both halves use them: the gateway
(`services/hik_gateway.py`, the HTTP) and the contract (`services/hik_api.py`,
the paths and payloads) -- and the contract is the file «ХК-2» rewrites, so it
must not own the types the reconciler branches on. `hik_gateway` re-exports all
of them; callers import them from there.

The failures decide what the reconciler does next, so they are distinct types
and never one error with a flag:

  * `HikRefused` -- the portal answered and said no (a 4xx). That person's row
    goes `failed` with the portal's sentence and climbs the backoff ladder; the
    walk goes on to the next person.
  * `HikAuthError` -- the keys themselves were refused. Nothing else can work,
    so the walk stops, the card goes red and management hears once a day.
  * `HikContractPending` -- the operation is not wired yet: its path is in the
    guide nobody here has read. Not a failure of anybody's row; the card says
    «Контракт API ще не підключено» and the rows wait.
  * `HikOutage` -- the network or the portal is down past the retries. The walk
    stops where it is; the done persons stay done and the rest wait for the
    next run.
  * `HikUncertain` -- a write whose answer was lost. A refusal of that one
    person with `UNCERTAIN_WRITE`, never a blind resend (amendment I, M-2).
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class HikRef:
    """How a call names one portal person: the platform's id when known, and the code.

    Either may be None -- a person the API added without a code, a row whose add
    has not happened yet -- and `hik_api.py` names the person by whichever of the
    two its calls take.
    """

    code: str | None
    person_id: str | None = None


@dataclass(frozen=True)
class PortalPerson:
    """One person as the portal lists them -- the portal's view, never our row.

    Named apart from `database.models.HikPerson` (the mirror row) on purpose: the
    two used to share a name and each importer had to alias one of them.

    `code` is None for a person the portal keeps no «Идентификатор» for. The name
    comes as the two fields when the portal stores two, else in `full_name`
    when it stores one (amendment B). `face` and `access_level_id` are None when
    the list cannot say; a level here is the person's own, not one inherited
    from the department -- the ERP never sets one (amendment I, H-1) and only
    records what it sees.

    The three fields the revoke rules run on (amendment I, H-2):

      * `department_id` -- the department the person sits in, None when the
        list does not say. The level that opens the door sits there.
      * `has_validity` -- whether the person record carries effective-period
        fields at all: True / False when the list was read, None when it could
        not tell. None keeps a door that must be taken `pending`
        («спосіб визначить проба») rather than guessing a way.
      * `valid_until` -- the end of the effective period when it has one.
      * `validity_unreadable` -- an end that is there but cannot be read as a
        day: neither open nor closed, so the period re-check skips the person
        rather than reopen a door every run.
    """

    code: str | None
    first_name: str
    last_name: str
    person_id: str | None = None
    face: bool | None = None
    access_level_id: str | None = None
    full_name: str = ""
    department_id: str | None = None
    has_validity: bool | None = None
    valid_until: date | None = None
    validity_unreadable: bool = False

    def validity_closed(self, today: date) -> bool:
        """Whether the period has ended: the last valid day is before `today`."""
        return self.valid_until is not None and self.valid_until < today

    def validity_taken(self, today: date) -> bool:
        """Whether a period the ERP closed still reads as closed.

        The ERP ends it yesterday; a portal that keeps the end as UTC
        «yesterday 23:59:59Z» shows today's Kyiv date, so here an end on or
        before `today` is closed -- never «reopened» by the time zone alone.
        """
        return self.valid_until is not None and self.valid_until <= today


@dataclass(frozen=True)
class HikCatalogItem:
    """A department or an access level: the portal's id and the name it shows."""

    id: str
    name: str


@dataclass(frozen=True)
class PortalDepartment(HikCatalogItem):
    """A department, and the access level the portal shows on it.

    Access is membership of the department that carries the level (amendment
    I, H-1), so the reconciler reads it every run: the gate before any add,
    and the re-check of every `revoked` row. `level_known` is False when the
    list did not say whether the department has a level at all -- distinct
    from a department the list shows without one.
    """

    access_level_id: str | None = None
    access_level_name: str | None = None
    level_known: bool = False

    @property
    def carries_level(self) -> bool:
        return self.level_known and self.access_level_id is not None


class HikError(Exception):
    """Any failure of a call to the portal."""


class HikRefused(HikError):  # noqa: N818 — the design's name, used by every «ХК» brief
    """The portal refused one request: its HTTP status and its own sentence."""

    def __init__(self, code: int | str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


class HikAuthError(HikError):
    """The keys were refused: the token call answered 401/403, or no token."""


class HikContractPending(HikError):  # noqa: N818 — the design's name
    """An operation whose path and payload wait for the developer guide («ХК-2»)."""

    def __init__(self, operation: str) -> None:
        self.operation = operation
        super().__init__(f"Контракт API ще не підключено: {operation}")


class HikOutage(HikError):  # noqa: N818 — the design's name
    """The portal could not be reached, or kept failing, past the retries."""


# What a row says after a write whose answer never came (amendment I, M-2).
UNCERTAIN_WRITE = "портал не відповів; наступна звірка спочатку прочитає список"


class HikUncertain(HikRefused):
    """A write that may or may not have reached the portal: the request left, no
    answer came back (a read timeout, a dropped connection, a 5xx).

    Never sent again blindly -- an `add_person` repeated after a lost answer is a
    second person and a seat of the 100-person cap. The row goes `failed` with
    `UNCERTAIN_WRITE`, and the next run's list read decides what happened.
    """

    def __init__(self) -> None:
        super().__init__("timeout", UNCERTAIN_WRITE)
