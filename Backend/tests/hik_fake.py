"""An in-memory Hik-Connect portal for the suite («ХК-1»).

`FakeHikGateway` speaks the `services.hik_gateway.HikGateway` vocabulary and
nothing else -- no delete, no apply, exactly as the real one -- over a dict of
persons keyed by the platform's own id. The suite must never reach the Hik
cloud: the plant's keys are in the container's `.env`, and
`conftest.no_outbound_hik` hands this class to anything that asks
`hik_sync.gateway_factory()` for a gateway.

Access works as the portal's does since amendment D: a person can walk in when
their department carries the level and their period has not ended
(`can_enter`). The ERP's own grant is only ever the department (amendment I).

The knobs are the failures the reconciler branches on and the shapes the
guide may turn out to have:

  * `refuse_next(code, message, op=...)` -- the next call about that person
    (or the next call of that operation about them) is a 4xx;
  * `outage_after(n)` -- after `n` successful writes every call is an outage;
  * `auth_refused` -- the keys are refused on the next call;
  * `pending` -- operations that raise `HikContractPending`, by their names;
  * `faces_known=False` -- a portal whose list cannot say who has a face;
  * `face_upload=False` -- a portal that takes no face over the API;
  * `levels_known=True` -- a list that names each person's own access level;
  * `validity=False` -- a portal with no effective period on a person;
  * `validity_reported=False` -- a list that does not say whether a person
    carries one (`has_validity` None: the way a door is taken stays unknown);
  * `lose_answer(code)` -- the next write for that code reaches the portal (or
    not) and its answer never comes back (`HikUncertain`, amendment I, M-2);
  * `hidden` -- codes a broken list leaves out (a lost page, M-3);
  * `department_level(None)` -- the configured department loses its level;
  * `own_codes=True` -- a platform that ignores the caller's code and
    generates its own (amendment B);
  * `returns_code=False` -- an add that answers the platform's id and no code,
    which only a later list reads back.
"""

from collections import deque
from dataclasses import dataclass, replace
from datetime import date

from core.quarantine import refuse_in_quarantine
from services.hik_gateway import (
    HikAuthError,
    HikCatalogItem,
    HikContractPending,
    HikOutage,
    HikRef,
    HikRefused,
    HikUncertain,
    PortalDepartment,
    PortalPerson,
)

# The department the suite's settings pick, and the «Архів» without a level.
HOME = "dep-1"
ARCHIVE = "dep-9"


@dataclass
class FakePerson:
    code: str | None
    last_name: str
    first_name: str
    person_id: str
    department_id: str | None = None
    level_id: str | None = None
    face: bool = False
    face_bytes: bytes | None = None
    valid_until: date | None = None
    # An end the portal shows that the reader cannot turn into a day.
    validity_unreadable: bool = False


class FakeHikGateway:
    def __init__(
        self,
        *,
        faces_known: bool = True,
        face_upload: bool = True,
        levels_known: bool = False,
        validity: bool = True,
        validity_reported: bool = True,
        own_codes: bool = False,
        returns_code: bool = True,
    ) -> None:
        self.persons: dict[str, FakePerson] = {}
        self.departments = [
            PortalDepartment(HOME, "Prometeya", "lvl-1", "Prometeya", level_known=True),
            PortalDepartment(ARCHIVE, "Архів", level_known=True),
        ]
        self.levels = [HikCatalogItem("lvl-1", "Prometeya")]
        self.calls: list[tuple[str, str]] = []
        self.faces_known = faces_known
        self.face_upload = face_upload
        self.levels_known = levels_known
        self.validity = validity
        self.validity_reported = validity_reported
        self.hidden: set[str] = set()
        self.own_codes = own_codes
        self.returns_code = returns_code
        self.auth_refused = False
        self.pending: set[str] = set()
        self._refusals: dict[str, deque[tuple[str | None, int, str]]] = {}
        self._lost: dict[str, deque[tuple[str | None, bool]]] = {}
        self._answer_lost = False
        self._outage_after: int | None = None
        self._writes = 0
        self._next_id = 1
        self._next_code = 101

    # ---- the knobs ------------------------------------------------------------

    def seed(
        self,
        code: str | None,
        last_name: str,
        first_name: str,
        *,
        face: bool = False,
        level_id: str | None = None,
        department_id: str | None = HOME,
    ) -> FakePerson:
        """A person who is in the portal already -- typed by hand, or imported."""
        person = FakePerson(
            code=code,
            last_name=last_name,
            first_name=first_name,
            person_id=self._new_id(),
            department_id=department_id,
            level_id=level_id,
            face=face,
        )
        self.persons[person.person_id] = person
        return person

    def by_code(self, code: str) -> FakePerson:
        return next(p for p in self.persons.values() if p.code == code)

    def has(self, code: str) -> bool:
        return any(p.code == code for p in self.persons.values())

    def department_level(self, level_id: str | None, *, known: bool = True) -> None:
        """What the owner does in the portal to the configured department's level."""
        self.departments = [
            replace(d, access_level_id=level_id, level_known=known) if d.id == HOME else d
            for d in self.departments
        ]

    def can_enter(self, code: str, today: date) -> bool:
        """The portal's own answer: a level on the department or on the person,
        and a period that has not ended."""
        person = self.by_code(code)
        department = next((d for d in self.departments if d.id == person.department_id), None)
        level = person.level_id or (department.access_level_id if department else None)
        ended = person.valid_until is not None and person.valid_until < today
        return level is not None and not ended

    def lose_by_hand(self, code: str) -> None:
        """What the owner does in the portal to free a slot; the ERP never does it."""
        del self.persons[self.by_code(code).person_id]

    def refuse_next(
        self, code: str, message: str, status: int = 400, *, op: str | None = None
    ) -> None:
        self._refusals.setdefault(code, deque()).append((op, status, message))

    def lose_answer(self, code: str, *, op: str | None = None, applied: bool = True) -> None:
        """The next write for `code` times out after it was sent: done in the
        portal when `applied`, not done otherwise -- the ERP cannot tell which."""
        self._lost.setdefault(code, deque()).append((op, applied))

    def outage_after(self, writes: int | None) -> None:
        self._outage_after = writes

    def writes(self) -> list[tuple[str, str]]:
        reads = ("list_persons", "list_departments", "list_access_levels", "face_state")
        return [call for call in self.calls if call[0] not in reads]

    # ---- the plumbing ---------------------------------------------------------

    def _new_id(self) -> str:
        value = f"p-{self._next_id}"
        self._next_id += 1
        return value

    def _gate(self, operation: str, code: str | None = "") -> None:
        refuse_in_quarantine("Hik-Connect")
        if self.auth_refused:
            raise HikAuthError("Invalid AppKey")
        if operation in self.pending:
            raise HikContractPending(operation)
        if self._outage_after is not None and self._writes >= self._outage_after:
            raise HikOutage("портал не відповів за 3 спроби")
        queue = self._refusals.get(code or "")
        if queue and queue[0][0] in (None, operation):
            _, status, message = queue.popleft()
            raise HikRefused(status, message)
        self.calls.append((operation, code or ""))
        lost = self._lost.get(code or "")
        if lost and lost[0][0] in (None, operation):
            _, applied = lost.popleft()
            if not applied:
                raise HikUncertain()
            self._answer_lost = True

    def _wrote(self) -> None:
        self._writes += 1
        if self._answer_lost:
            self._answer_lost = False
            raise HikUncertain()

    def _person(self, ref: HikRef) -> FakePerson:
        """By the platform's id when the call names one, else by the code."""
        if ref.person_id is not None:
            person = self.persons.get(ref.person_id)
        else:
            person = next((p for p in self.persons.values() if p.code == ref.code), None)
        if person is None:
            raise HikRefused(404, "Person does not exist")
        return person

    def _code_of(self, ref: HikRef) -> str | None:
        """The code a refusal is keyed by: the person's, whatever the call named."""
        if ref.person_id is not None and ref.person_id in self.persons:
            return self.persons[ref.person_id].code
        return ref.code

    # ---- the vocabulary -------------------------------------------------------

    async def list_departments(self) -> list[PortalDepartment]:
        self._gate("list_departments")
        return list(self.departments)

    async def list_access_levels(self) -> list[HikCatalogItem]:
        self._gate("list_access_levels")
        return list(self.levels)

    async def list_persons(self) -> list[PortalPerson]:
        self._gate("list_persons")
        return [
            PortalPerson(
                code=p.code,
                first_name=p.first_name,
                last_name=p.last_name,
                person_id=p.person_id,
                face=p.face if self.faces_known else None,
                access_level_id=p.level_id if self.levels_known else None,
                department_id=p.department_id,
                has_validity=self.validity if self.validity_reported else None,
                valid_until=p.valid_until if self.validity else None,
                validity_unreadable=p.validity_unreadable if self.validity else False,
            )
            for p in self.persons.values()
            if p.code is None or p.code not in self.hidden
        ]

    async def add_person(
        self,
        code: str,
        first_name: str,
        last_name: str,
        full_name: str,
        department_id: str | None,
    ) -> HikRef:
        self._gate("add_person", code)
        stored = code
        if self.own_codes:
            stored = f"Prs{self._next_code:07d}"
            self._next_code += 1
        if any(p.code == stored for p in self.persons.values()):
            raise HikRefused(409, "Person ID already exists")
        person = FakePerson(
            code=stored,
            last_name=last_name,
            first_name=first_name,
            person_id=self._new_id(),
            department_id=department_id,
        )
        self.persons[person.person_id] = person
        self._wrote()
        return HikRef(stored if self.returns_code else None, person.person_id)

    async def rename_person(
        self, ref: HikRef, first_name: str, last_name: str, full_name: str
    ) -> None:
        self._gate("rename_person", self._code_of(ref))
        person = self._person(ref)
        person.first_name = first_name
        person.last_name = last_name
        self._wrote()

    async def grant_access(self, ref: HikRef, level_id: str) -> None:
        self._gate("grant_access", self._code_of(ref))
        self._person(ref).level_id = level_id
        self._wrote()

    async def set_validity(self, ref: HikRef, ends_on: date | None) -> bool:
        if not self.validity:
            # The real gateway answers this without a request, so nothing is
            # recorded either.
            return False
        self._gate("set_validity", self._code_of(ref))
        self._person(ref).valid_until = ends_on
        self._wrote()
        return True

    async def move_person(self, ref: HikRef, department_id: str | None) -> None:
        self._gate("move_person", self._code_of(ref))
        self._person(ref).department_id = department_id
        self._wrote()

    async def revoke_access(self, ref: HikRef) -> None:
        self._gate("revoke_access", self._code_of(ref))
        self._person(ref).level_id = None
        self._wrote()

    async def upload_face(self, ref: HikRef, jpeg: bytes) -> None:
        if not self.face_upload:
            raise HikContractPending("upload_face")
        self._gate("upload_face", self._code_of(ref))
        person = self._person(ref)
        person.face = True
        person.face_bytes = jpeg
        self._wrote()

    async def face_state(self, ref: HikRef) -> bool | None:
        self._gate("face_state", self._code_of(ref))
        return self._person(ref).face if self.faces_known else None
