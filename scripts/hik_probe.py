"""Reads the Hik-Connect portal once and says what the read side makes of it -- never a write («ХК-2a»).

    docker compose cp scripts/hik_probe.py backend:/app/
    docker compose exec -T -w /app backend python hik_probe.py

Runs inside the backend container on the plant, with the plant's `.env` (the
two keys and, if set, `HIK_API_BASE`), at the owner's hand. The output is
pasted into the chat, so it carries no key and no token by construction: the
token line names only the domain and the lifetime.

In order, each step on its own -- a refused path prints «path unknown: <op>»
and the probe goes on to the next:

  1. the token: «token: ok, areaDomain: …, expires in …»;
  2. the departments, each with the access level it carries -- the door is the
     department's (amendment I, H-1), so this line decides whether anybody can
     be added;
  3. the access levels;
  4. the persons: how many, how many carry effective-period fields (the way a
     door is taken depends on it, H-2), and the first five with code, name,
     face, department and whether the period fields are there;
  5. access events -- the optional last step. No public source names a
     read-only path for them, so nothing is sent: it says so («ХК-6» waits for
     the guide).

Every path and field the read side uses is [third-party, unverified]
(`Backend/services/hik_api.py`); this run is what confirms them. After each
list it prints the key sets of the answer, of `data` and of the first row --
keys only, never a value -- so «validity: absent» can be told from «the key
was named otherwise». A shape none of the readers knows prints the key set
the portal answered with.

It takes the run's lock (`hik:lock`) and leaves the shared token alone, so a
sync is never cut off by it; while a run holds the lock it says so and sends
nothing.

Exit 0 when every step answered, 1 when any failed, 2 without keys, 3 while a
run holds the lock.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Awaitable, Callable
from typing import Any

from core.quarantine import QuarantineRefusalError
from services import hik_sync
from services.hik_gateway import (
    HikAuthError,
    HikContractPending,
    HikOutage,
    HikRefused,
    HttpHikGateway,
    PortalDepartment,
    PortalPerson,
)

FIRST = 5


def say(line: str = "") -> None:
    print(line, flush=True)


def _lifetime(seconds: int | None) -> str:
    if seconds is None:
        return "unknown (expireTime unreadable)"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    return f"{days} d {hours} h {rest // 60} min" if days else f"{hours} h {rest // 60} min"


def _level(department: PortalDepartment) -> str:
    if not department.level_known:
        return "level: not reported"
    if department.access_level_id is None:
        return "level: none"
    name = f" ({department.access_level_name})" if department.access_level_name else ""
    return f"level: {department.access_level_id}{name}"


def _person(person: PortalPerson, departments: dict[str, PortalDepartment]) -> str:
    name = " ".join(f"{person.last_name} {person.first_name}".split()) or person.full_name or "—"
    face = {True: "yes", False: "no", None: "unknown"}[person.face]
    where = person.department_id or "—"
    if person.department_id in departments:
        where = f"{where} ({departments[person.department_id].name})"
    period = "present" if person.has_validity else "absent"
    if person.validity_unreadable:
        period = "present, the end unreadable"
    elif person.has_validity and person.valid_until is not None:
        period = f"present, ends {person.valid_until.isoformat()}"
    code = person.code or f"(no code; id {person.person_id})"
    return f"  {code} · {name} · face: {face} · department: {where} · validity: {period}"


async def _step(op: str, run: Callable[[], Awaitable[Any]]) -> tuple[bool, Any]:
    """One read, its failure said in one line; (answered, the value)."""
    try:
        return True, await run()
    except HikContractPending as e:
        say(f"shape unknown: {e.operation}")
    except HikAuthError as e:
        say(f"token refused: {op} ({e})")
    except HikRefused as e:
        say(f"path unknown: {op} ({e.code}: {e.message or 'no sentence'})")
    except HikOutage as e:
        say(f"unreachable: {op} ({e})")
    return False, None


def _keys(gateway: HttpHikGateway, op: str) -> None:
    """The key names the list answered with -- never a value."""
    keys = gateway.keys_seen.get(op)
    if keys is not None:
        say(f"  keys: answer {keys['answer']}, data {keys['data']}, first row {keys['row']}")


async def probe(gateway: HttpHikGateway) -> int:
    async with hik_sync.holding_the_lock() as held:
        if not held:
            say("звірка виконується — спробуйте пізніше")
            return 3
        return await _probe(gateway)


async def _probe(gateway: HttpHikGateway) -> int:
    started = time.monotonic()
    failed = 0

    try:
        check = await gateway.check_keys()
    except QuarantineRefusalError as e:
        say(f"refused: {e}")
        return 1
    except HikAuthError as e:
        say(f"token: refused — {e}")
        return 1
    except (HikRefused, HikOutage) as e:
        say(f"token: failed — {e}")
        return 1
    say(f"token: ok, areaDomain: {check.domain}, expires in {_lifetime(check.expires_in)}")

    ok, departments = await _step("list_departments", gateway.list_departments)
    by_id: dict[str, PortalDepartment] = {}
    if ok:
        by_id = {d.id: d for d in departments}
        carrying = sum(1 for d in departments if d.carries_level)
        say(f"departments: {len(departments)}, {carrying} carry an access level")
        for department in departments:
            say(f"  {department.id} · {department.name} · {_level(department)}")
        _keys(gateway, "list_departments")
    else:
        failed += 1

    ok, levels = await _step("list_access_levels", gateway.list_access_levels)
    if ok:
        say(f"access levels: {len(levels)}")
        for level in levels:
            say(f"  {level.id} · {level.name}")
        _keys(gateway, "list_access_levels")
    else:
        failed += 1

    ok, persons = await _step("list_persons", gateway.list_persons)
    if ok:
        with_period = sum(1 for p in persons if p.has_validity)
        with_department = sum(1 for p in persons if p.department_id)
        say(
            f"persons: {len(persons)}; validity fields on {with_period}, "
            f"a department on {with_department}"
        )
        for person in persons[:FIRST]:
            say(_person(person, by_id))
        _keys(gateway, "list_persons")
    else:
        failed += 1

    say("access events: path unknown — no read-only path in any public source; nothing sent")

    say(f"elapsed: {time.monotonic() - started:.1f} s; failed steps: {failed}")
    return 1 if failed else 0


def main() -> int:
    gateway = hik_sync.gateway_factory()
    if not isinstance(gateway, HttpHikGateway):
        say("keys: not set — HIK_APP_KEY and HIK_SECRET_KEY must both be in .env")
        return 2
    return asyncio.run(probe(gateway))


if __name__ == "__main__":
    sys.exit(main())
