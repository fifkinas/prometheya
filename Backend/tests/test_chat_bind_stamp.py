"""
Structural pin: every place that binds a Telegram chat stamps `tg_bound_at` (P-154 A2).

A private chat's id is the person's own Telegram id, so a chat cleared and
bound again comes back with the SAME `tg_chat_id`. The home door tells the new
binding from the old one only by `workers.tg_bound_at`
(`core/home_session.home_door_open`): a bind site that forgets the stamp
revives every home session and the old home password from before the clear.
Two sites bind today, `auth_bot._bind_chat` and
`foreman_service.undo_promotion_password`, and nothing but habit kept a third
from forgetting. This test is that habit, written down: every assignment of a
value other than None to `tg_chat_id` anywhere under `Backend/` (outside
`tests/` and `alembic/`) has an assignment to `tg_bound_at` in the same
function. Clearing a chat (`= None`) binds nothing and needs no stamp.

Source-level, over the AST, like `test_sql_surface.py`: a bind site is a
property of the code that exists, not of the paths the suite happens to run.
"""

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SKIPPED_DIRS = {"tests", "alembic"}

CHAT = "tg_chat_id"
STAMP = "tg_bound_at"

# Today's bind sites, by file and function: the scan must see both, so a
# change that hides them from it (a renamed column, a new spelling of the
# write) fails here instead of passing with nothing to check.
KNOWN_BIND_SITES = {
    ("auth_bot.py", "_bind_chat"),
    ("services/foreman_service.py", "undo_promotion_password"),
}


def _is_none(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is None


def _attribute_writes(target: ast.expr, value: ast.expr | None):
    """(name, value) for every attribute an assignment target writes."""
    if isinstance(target, ast.Attribute):
        yield target.attr, value
    elif isinstance(target, ast.Starred):
        yield from _attribute_writes(target.value, None)
    elif isinstance(target, (ast.Tuple, ast.List)):
        values: list[ast.expr | None]
        if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
            values = list(value.elts)
        else:
            values = [None] * len(target.elts)  # unknown: counted as a value
        for element, element_value in zip(target.elts, values, strict=True):
            yield from _attribute_writes(element, element_value)


def _writes(node: ast.AST):
    """(name, value) for every column-shaped write this one node makes.

    `value` is None when the written value cannot be read off the node; such a
    write counts as a real value, never as a clear.
    """
    if isinstance(node, ast.Assign):
        for target in node.targets:
            yield from _attribute_writes(target, node.value)
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        yield from _attribute_writes(node.target, node.value)
    elif isinstance(node, ast.Call):
        # `update(Worker).values(tg_chat_id=...)`, `Worker(tg_chat_id=...)`.
        for keyword in node.keywords:
            if keyword.arg is not None:
                yield keyword.arg, keyword.value
        # setattr(worker, "tg_chat_id", chat)
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
            and len(node.args) == 3
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            yield node.args[1].value, node.args[2]
    elif isinstance(node, ast.Dict):
        # `.values({"tg_chat_id": ...})`
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                yield key.value, value


class _Scopes(ast.NodeVisitor):
    """For each function (and the module), whether it binds a chat and whether it stamps."""

    def __init__(self) -> None:
        self.stack: list[str] = ["<module>"]
        self.binds: dict[str, list[int]] = {}
        self.stamps: set[str] = set()

    def _scope(self) -> str:
        return ".".join(self.stack)

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, name: str) -> None:
        self.stack.append(name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node, node.name)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._enter(node, f"<lambda:{node.lineno}>")

    def visit(self, node: ast.AST) -> None:
        for name, value in _writes(node):
            if name == CHAT and not _is_none(value):
                self.binds.setdefault(self._scope(), []).append(getattr(node, "lineno", 0))
            elif name == STAMP:
                self.stamps.add(self._scope())
        super().visit(node)


def bind_sites(source: str) -> dict[str, list[int]]:
    """Every scope that binds a chat, with the lines of its binds."""
    scopes = _Scopes()
    scopes.visit(ast.parse(source))
    return scopes.binds


def unstamped_binds(source: str) -> list[str]:
    """`function:line` for every chat bind whose function never writes `tg_bound_at`."""
    scopes = _Scopes()
    scopes.visit(ast.parse(source))
    return [
        f"{scope.removeprefix('<module>.')}:{line}"
        for scope, lines in scopes.binds.items()
        if scope not in scopes.stamps
        for line in lines
    ]


def _backend_sources():
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND)
        if relative.parts[0] in SKIPPED_DIRS:
            continue
        yield relative.as_posix(), path.read_text(encoding="utf-8")


def test_every_chat_bind_stamps_tg_bound_at():
    offenders = [
        f"{name} {site}" for name, source in _backend_sources() for site in unstamped_binds(source)
    ]
    assert offenders == [], (
        "These functions give a worker a Telegram chat without stamping "
        "`tg_bound_at = now_kyiv()` beside it, so a chat bound again would revive "
        "the home sessions from before the clear (docs/auth.md «Вхід з дому»): "
        f"{offenders}"
    )


def test_the_scan_sees_todays_two_bind_sites():
    seen = {
        (name, scope.rsplit(".", 1)[-1])
        for name, source in _backend_sources()
        for scope in bind_sites(source)
    }
    assert not KNOWN_BIND_SITES - seen, KNOWN_BIND_SITES - seen


# A third bind site of tomorrow, in the shapes the scan must catch. Parsed
# here, never written into the code base: the failure path is covered without
# a broken production file.
SYNTHETIC = """
from sqlalchemy import update


async def forgets_the_stamp(db, worker, chat):
    worker.tg_chat_id = chat


async def stamps_it(db, worker, chat):
    worker.tg_chat_id = str(chat)
    worker.tg_bound_at = now_kyiv()


async def stamps_it_only_when_the_chat_differs(db, worker, chat):
    if worker.tg_chat_id != chat:
        worker.tg_bound_at = now_kyiv()
    worker.tg_chat_id = chat


async def clears_it(db, worker):
    worker.tg_chat_id = None


async def binds_through_update(db, worker_id, chat):
    await db.execute(update(Worker).where(Worker.id == worker_id).values(tg_chat_id=chat))


async def binds_through_a_dict(db, worker_id, chat):
    await db.execute(update(Worker).values({"tg_chat_id": chat}))


async def clears_through_update(db, chat):
    await db.execute(update(Worker).where(Worker.tg_chat_id == chat).values(tg_chat_id=None))


def builds_a_row(chat):
    return Worker(full_name="Тестовий Петро", tg_chat_id=chat)


def binds_by_setattr(worker, chat):
    setattr(worker, "tg_chat_id", chat)


def stamps_in_the_wrong_function(worker, chat):
    worker.tg_bound_at = now_kyiv()

    def inner():
        worker.tg_chat_id = chat

    inner()


def binds_in_a_tuple(worker, chat):
    worker.tg_chat_id, worker.full_name = chat, "Тестовий Петро"
"""


def test_the_rule_fails_a_bind_without_its_stamp():
    flagged = {site.rsplit(":", 1)[0] for site in unstamped_binds(SYNTHETIC)}
    assert flagged == {
        "forgets_the_stamp",
        "binds_through_update",
        "binds_through_a_dict",
        "builds_a_row",
        "binds_by_setattr",
        "stamps_in_the_wrong_function.inner",
        "binds_in_a_tuple",
    }
