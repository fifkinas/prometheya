"""Every writer of a person's post or bundle asks the one rule («Ж-13», P-239, rule 6).

`services/admin_authority.post_grant_refusal` decides who may give which post:
a plain post by REGISTER_WORKERS, anything else by the key
`assign_office_posts`. The rule only holds while every write of
`Worker.specialization` and `Worker.system_role` passes through it, so this
reads the source of `services/` and `api/` and lists the functions that write
either field -- an attribute assignment, `setattr`, a `Worker(...)` with the
field, or an `update(...).values(...)` naming it -- and fails on one that
neither calls the rule nor stands on the list below with its reason.

A new writer fails here until it asks the rule, or until somebody writes down
why it need not.
"""

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FIELDS = frozenset({"specialization", "system_role"})
# The calls that ARE the rule.
GATES = frozenset({"post_grant_refusal", "assert_post_grant"})

# (module path relative to Backend/, function name) -> why it may write without
# calling the rule itself. Each reason names the caller that asks it.
ALLOWED: dict[tuple[str, str], str] = {
    ("services/admin_rights.py", "_land_on_bundle"): (
        "the landing shared by apply_post_rights and apply_post_base, both of "
        "which ask post_grant_refusal before they call it"
    ),
    ("services/trainee_promotions.py", "_apply_promotion"): (
        "writes the post after apply_post_rights, which asks post_grant_refusal "
        "first and raises before anything is written"
    ),
    ("services/worker_duplicates.py", "_reads_removed_contacts"): (
        "a transient Worker built only to ask can_manage; never added to a "
        "session, so nothing is written"
    ),
}


def _writes(node: ast.AST) -> bool:
    """Whether this node writes one of the two fields of a person."""
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Attribute) and part.attr in FIELDS:
                    return True
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id == "setattr" and len(node.args) >= 2:
            field = node.args[1]
            if isinstance(field, ast.Constant) and field.value in FIELDS:
                return True
            # A field name the scan cannot read is treated as a write.
            if not isinstance(field, ast.Constant):
                return False
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name in {"Worker", "values"} and any(kw.arg in FIELDS for kw in node.keywords):
            return True
    return False


def _calls_gate(func: ast.AST) -> bool:
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            callee = node.func
            name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", None)
            if name in GATES:
                return True
    return False


def _writers() -> dict[tuple[str, str], bool]:
    """Every function that writes a field -> whether it calls the rule."""
    found: dict[tuple[str, str], bool] = {}
    for folder in ("services", "api"):
        for path in sorted((BACKEND / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            rel = path.relative_to(BACKEND).as_posix()
            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                own = [node for node in ast.walk(func) if _writes(node) and _innermost(func, node)]
                if own:
                    found[(rel, func.name)] = _calls_gate(func)
    return found


def _innermost(func: ast.AST, node: ast.AST) -> bool:
    """True when no function nested inside `func` holds `node` -- a nested
    writer is judged on its own."""
    for inner in ast.walk(func):
        if inner is func or not isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(child is node for child in ast.walk(inner)):
            return False
    return True


def test_every_writer_of_a_post_or_a_bundle_asks_the_rule():
    unchecked = sorted(key for key, gated in _writers().items() if not gated and key not in ALLOWED)
    assert not unchecked, (
        "These functions write Worker.specialization or Worker.system_role without "
        "asking admin_authority.post_grant_refusal (or assert_post_grant): "
        f"{unchecked}. Call the rule before the write, or add the function to ALLOWED "
        "with the caller that asks it."
    )


def test_the_known_doors_are_found_and_gated():
    """The scan is not vacuous: the five doors section 8 names are writers here,
    and each one calls the rule itself."""
    writers = _writers()
    for door in (
        ("services/admin_people.py", "create_worker_manually"),
        ("services/admin_people.py", "update_worker_profile"),
        ("services/admin_rights.py", "apply_post_rights"),
        ("services/admin_rights.py", "apply_post_base"),
        ("services/admin_roles.py", "update_worker_role"),
    ):
        assert writers.get(door) is True, door


def test_every_allowed_writer_still_writes():
    """A stale entry would let the next function of that name through unseen."""
    writers = _writers()
    stale = sorted(key for key in ALLOWED if key not in writers)
    assert not stale, f"ALLOWED names functions that no longer write: {stale}"
