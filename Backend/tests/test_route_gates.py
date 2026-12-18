"""Every route carries a gate, or is on the public list («M2-20a», 03.10.2026).

The vibe-coded apps of the census fell to a route somebody shipped without a
right. Here a gate is a dependency FastAPI actually runs — the resolved tree,
including the router's and the include's own lists — and the routes without
one are exactly the list in `docs/security-checklist.md`, «The routes without a
gate dependency». A new route without a right fails here; so does a public
route that gained a gate without the list being told, because the list is
what a reviewer reads.
"""

from collections.abc import Callable, Iterator
from typing import Any

from fastapi.routing import APIRoute, APIWebSocketRoute

from api.routers import door_events
from api.routers.instructions import instruction_reader
from api.routers.print_agent import agent_transport_gate, authenticated_agent
from api.routers.production import bind_gate, station_gate, station_lan_gate
from core.home_session import get_home_user
from core.netpolicy import require_factory_lan
from core.permissions import Permission
from core.security import (
    RequireAnyPermission,
    RequirePermission,
    RequireProgrammer,
    RequireRank,
    get_current_user,
)
from main import app

GATES: set[Callable[..., Any]] = {
    get_current_user,
    station_gate,
    # LAN only, no cookie: answers 403 off the factory LAN (the unseated beat, «О-4c»).
    station_lan_gate,
    bind_gate,
    agent_transport_gate,
    authenticated_agent,
    instruction_reader,
    require_factory_lan,
    # «СК-45»: the home cookie under its own key; it opens the home router's reads only.
    get_home_user,
}

# The checklist's table, method by method. `WS` is the socket: its handshake
# reads the cookie itself (`api/routers/websocket.py`), not through a dependency.
PUBLIC = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/identify"),
    ("POST", "/api/v1/auth/set-first-password"),
    ("POST", "/api/v1/auth/kiosk-unlock"),
    ("GET", "/api/v1/auth/check"),
    ("GET", "/api/v1/auth/device-status/{request_id}"),
    ("POST", "/api/v1/auth/logout"),
    ("WS", "/ws"),
    ("POST", "/api/v1/foreman/request-auth"),
    ("GET", "/api/v1/foreman/auth-status/{poll_token}"),
    ("POST", "/api/v1/foreman/auth-status/{poll_token}"),
    # «СК-53» (P-197.1): the bind code is the second half of the door; the
    # poll it names is the only credential, and the door's bucket meters it.
    ("POST", "/api/v1/foreman/bind-code"),
    ("GET", "/api/v1/foreman/check-session"),
    ("POST", "/api/v1/foreman/confirm-auth/{confirm_token}"),
    ("POST", "/api/v1/foreman/deny-auth/{confirm_token}"),
    # «СК-45»: the door from home -- number + home password, then the press in the
    # bound chat; the poll that sets the cookie once; the logout that ends it.
    ("POST", "/api/v1/home/login"),
    ("POST", "/api/v1/home/login-status/{poll_token}"),
    ("POST", "/api/v1/home/logout"),
    # «ХК-6»: the portal cannot carry a cookie -- the HMAC of the body is the door.
    ("GET", "/api/v1/hik/events/webhook"),
    ("POST", "/api/v1/hik/events/webhook"),
    ("GET", "/"),
    ("GET", "/health"),
    # «СК-20»: the deploy asks it on the plant's loopback before the swap.
    ("GET", "/api/v1/health/floor-quiet"),
}

# FastAPI's own schema pages; «M2-20l» turns them off in production.
SCHEMA_PAGES = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _calls(dependant: Any) -> Iterator[Any]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _is_gate(call: Any) -> bool:
    return (
        isinstance(call, RequirePermission | RequireAnyPermission | RequireRank | RequireProgrammer)
        or call in GATES
    )


def _routes(
    routes: list[Any], prefix: str = "", outer: tuple[Any, ...] = ()
) -> Iterator[tuple[str, str, bool]]:
    """(method, path, gated) for every route, through included routers.

    This FastAPI keeps an included router as one entry with its include
    context; an older one flattened it into `APIRoute`s. Both are walked, and
    the include's own `dependencies=` count as the route's.
    """
    for route in routes:
        context = getattr(route, "include_context", None)
        if context is not None:
            yield from _routes(
                context.included_router.routes,
                prefix + context.prefix,
                outer + tuple(dep.dependency for dep in context.dependencies),
            )
            continue
        if isinstance(route, APIRoute | APIWebSocketRoute):
            gated = any(_is_gate(call) for call in outer) or any(
                _is_gate(call) for call in _calls(route.dependant)
            )
            methods = route.methods if isinstance(route, APIRoute) else {"WS"}
            for method in methods:
                yield method, prefix + route.path, gated
        elif getattr(route, "path", None) in SCHEMA_PAGES:
            continue
        else:
            raise AssertionError(f"a route of a kind this test does not know: {route!r}")


def test_every_route_but_the_public_list_carries_a_gate():
    found = list(_routes(app.routes))
    assert len(found) > 250, f"the walk found {len(found)} routes -- the app holds ~300"

    ungated = {(method, path) for method, path, gated in found if not gated}

    assert ungated - PUBLIC == set(), (
        "routes without a gate: give each a right, or add it to the checklist's "
        "public list and to PUBLIC here with the reason"
    )
    assert PUBLIC - ungated == set(), (
        "on the public list but gated now (or gone): take it off the checklist and PUBLIC"
    )


def test_no_route_is_registered_under_the_closed_public_prefix():
    """«M2-31»: the sessionless `/api/v1/public/*` router is gone for good.

    It served the shop-floor TV, retired with «Р-27b»; two of its reads returned
    staff names to anyone who reached the site. The two count reads «Огляд»
    still needs live under `/api/v1/director/` behind `view_all_logs`, so
    nothing may come back under this prefix -- gated or not.
    """
    found = {path for _method, path, _gated in _routes(app.routes)}

    assert len(found) > 200
    assert {path for path in found if path.startswith("/api/v1/public")} == set()
    assert "/api/v1/director/production-today" in found
    assert "/api/v1/director/quality-today" in found


def test_a_gate_is_found_through_a_permission_class_and_through_a_wrapper():
    """The two shapes the walk must see: a right on the decorator, and a
    route-local dependency that itself depends on the session."""
    found = {(method, path): gated for method, path, gated in _routes(app.routes)}

    assert found[("GET", "/api/v1/orders")] is True
    assert found[("POST", "/api/v1/production/scan")] is True
    # «КЯ-1»: «Брак» at a work table behind the STATION gate, and the phone's
    # own behind the BIND gate.
    assert found[("POST", "/api/v1/production/defect")] is True
    assert found[("POST", "/api/v1/production/my-table/defect")] is True
    # «КЯ-10»: the phone's reasons list, behind the same BIND gate.
    assert found[("GET", "/api/v1/production/my-table/defect-reasons")] is True
    # «КЯ-13»: «Нічиї скани» and their batch credit, behind CORRECT_PRODUCTION.
    assert found[("GET", "/api/v1/production/unattributed")] is True
    assert found[("POST", "/api/v1/production/unattributed/recredit")] is True


def test_the_schema_pages_are_off_in_production():
    """«M2-20l»: the route map is a developer's tool, never served by the plant."""
    from main import schema_pages

    assert schema_pages("production") == {
        "openapi_url": None,
        "docs_url": None,
        "redoc_url": None,
    }
    assert schema_pages("Production")["openapi_url"] is None
    assert schema_pages("")["openapi_url"] == "/openapi.json"


def test_the_door_routes_keep_both_gates_the_strip_mirrors():
    """«КЯ-15» review: `_sees_door` copies the door routes' two gates.

    Each door read carries RequireRank(SUPERVISOR_RANK) AND
    RequirePermission(VIEW_ALL_LOGS); loosening either side here without the
    strip (or the other way round) must fail a test.
    """
    from core.permissions import Permission
    from core.role_registry import SUPERVISOR_RANK

    base = door_events.router.prefix
    wanted = {f"{base}/day", f"{base}/workers/{{worker_id}}/days"}
    seen: set[str] = set()
    for route in door_events.router.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path not in wanted and "export" not in route.path:
            continue
        calls = list(_calls(route.dependant))
        assert any(
            isinstance(call, RequireRank) and call.rank == SUPERVISOR_RANK for call in calls
        ), route.path
        assert any(
            isinstance(call, RequirePermission)
            and call.required_permission == Permission.VIEW_ALL_LOGS
            for call in calls
        ), route.path
        seen.add(route.path)
    assert wanted <= seen
    assert any("export" in path for path in seen)


def test_the_day_timeline_reads_are_gated():
    """«КЯ-15»: the days read sits behind the day read's gate, and the phone's behind the session."""
    found = {(method, path): gated for method, path, gated in _routes(app.routes)}
    for route in (
        ("GET", "/api/v1/production/worker/{worker_id}"),
        ("GET", "/api/v1/production/worker/{worker_id}/days"),
        ("GET", "/api/v1/auth/profile/production/days"),
    ):
        assert found.get(route) is True, route


def test_the_bind_route_carries_the_move_routes_gates_exactly():
    """«СК-28»: «Закріпити за столом» is the move's sibling -- same right, same buckets."""
    from api.routers import devices
    from core.ratelimit import RateLimit

    def gates(path: str) -> list[tuple]:
        [route] = [
            r
            for r in devices.router.routes
            if isinstance(r, APIRoute) and r.path == path and "POST" in r.methods
        ]
        found: list[tuple] = []
        stack = list(route.dependant.dependencies)
        while stack:
            dep = stack.pop()
            call = dep.call
            if isinstance(call, RequirePermission):
                found.append(("right", call.required_permission))
            elif isinstance(call, RateLimit):
                found.append(("rate", call.bucket, call.limit, call.window, call.key_by))
            stack.extend(dep.dependencies)
        return sorted(found, key=repr)

    base = devices.router.prefix
    move = gates(f"{base}/devices/pages/{{device_id}}/move")
    bind = gates(f"{base}/devices/pages/{{device_id}}/bind")
    assert bind == move
    assert any(gate[0] == "right" for gate in bind)


def test_the_similar_read_carries_the_create_routes_gates_exactly():
    """«ДЛ-1a» (P-159 D3): «who is already there» is asked behind the create's own gate.

    The read lists names, payroll numbers and archive reasons across the
    plant, so it may not open wider than the door that adds a person; and it
    must not be narrower either, or the form would warn nobody who may press
    the button. Every gate on the two routes -- rights, ranks, any wrapper --
    is compared, so loosening or tightening one side alone fails here.
    """
    from api.routers import admin

    def gates(path: str, method: str) -> list[str]:
        [route] = [
            r
            for r in admin.router.routes
            if isinstance(r, APIRoute) and r.path == path and method in r.methods
        ]
        found: list[str] = []
        for call in _calls(route.dependant):
            if isinstance(call, RequirePermission):
                found.append(f"right:{call.required_permission}")
            elif isinstance(call, RequireAnyPermission | RequireRank | RequireProgrammer):
                found.append(f"{type(call).__name__}:{vars(call)!r}")
            elif call in GATES:
                found.append(f"gate:{getattr(call, '__name__', call)!r}")
        return sorted(found)

    base = admin.router.prefix
    create = gates(f"{base}/workers", "POST")
    similar = gates(f"{base}/workers/similar", "GET")
    assert create, "the create route lost its gate"
    assert similar == create

    found = {(method, path): gated for method, path, gated in _routes(app.routes)}
    assert found[("GET", "/api/v1/admin/workers/similar")] is True


def test_the_merge_and_the_empty_card_removal_are_behind_merge_workers_alone():
    """«ДЛ-1b» (P-159 D10): the three routes that delete a card read one right, the programmer's.

    A merge moves pay rows and has no undo, so each route carries exactly
    `RequirePermission(MERGE_WORKERS)` — not a wider right beside it, not a
    rank instead of it.
    """
    from api.routers import admin
    from core.permissions import Permission

    base = admin.router.prefix
    expected = {
        ("GET", f"{base}/workers/{{worker_id}}/merge-preview"),
        ("POST", f"{base}/workers/{{worker_id}}/merge"),
        ("POST", f"{base}/workers/{{worker_id}}/remove-empty"),
        # «ДЛ-1c»: the list «Можливі дублі», its marks, the tombstones, the dry run.
        ("GET", f"{base}/workers/duplicates"),
        ("GET", f"{base}/workers/removals"),
        ("POST", f"{base}/workers/distinct-pairs"),
        ("DELETE", f"{base}/workers/distinct-pairs"),
        ("GET", f"{base}/workers/{{worker_id}}/remove-empty-preview"),
    }
    for method, path in expected:
        [route] = [
            r
            for r in admin.router.routes
            if isinstance(r, APIRoute) and r.path == path and method in r.methods
        ]
        gates = [
            call
            for call in _calls(route.dependant)
            if isinstance(
                call, RequirePermission | RequireAnyPermission | RequireRank | RequireProgrammer
            )
        ]
        assert len(gates) == 1, (method, path, gates)
        assert isinstance(gates[0], RequirePermission)
        assert gates[0].required_permission == Permission.MERGE_WORKERS, (method, path)

    found = {(method, path): gated for method, path, gated in _routes(app.routes)}
    for method, path in expected:
        assert found[(method, path)] is True, (method, path)


def test_both_journal_routes_carry_the_cards_gate_exactly():
    """«Ж-14» (P-239): «Люди › Журнал» and the card's «Журнал» tab are one read.

    The card draws the tab for VIEW_ALL_LOGS and one of the two journal
    rights; the per-person route used to open on VIEW_ALL_LOGS alone, «Права»
    lines included, for every foreman no screen of his drew it for. Both
    routes now carry the card's gate and nothing else, and the list across
    people is in the walk above like any other route.
    """
    from api.routers import admin

    def gates(path: str) -> list[str]:
        [route] = [
            r
            for r in admin.router.routes
            if isinstance(r, APIRoute) and r.path == path and "GET" in r.methods
        ]
        found: list[str] = []
        for call in _calls(route.dependant):
            if isinstance(call, RequirePermission):
                found.append(f"right:{call.required_permission}")
            elif isinstance(call, RequireAnyPermission):
                found.append(f"any:{sorted(str(p) for p in call.required)}")
            elif call is get_current_user:
                continue  # The session under every right above, not a gate of its own.
            elif isinstance(call, RequireRank | RequireProgrammer) or call in GATES:
                found.append(f"other:{call!r}")
        return sorted(found)

    base = admin.router.prefix
    expected = sorted(
        [
            f"right:{Permission.VIEW_ALL_LOGS}",
            f"any:{sorted(str(p) for p in (Permission.VIEW_ACTION_LOGS, Permission.VIEW_PEOPLE_LOGS))}",
        ]
    )
    assert gates(f"{base}/worker/{{worker_id}}/journal") == expected
    assert gates(f"{base}/people-journal") == expected

    found = {(method, path): gated for method, path, gated in _routes(app.routes)}
    assert found[("GET", "/api/v1/admin/people-journal")] is True
    assert found[("GET", "/api/v1/admin/worker/{worker_id}/journal")] is True
