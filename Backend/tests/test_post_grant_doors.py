"""Every writer of a person's post or bundle asks the one rule («Ж-13», P-239, rule 6).

`services/admin_authority.post_grant_refusal` decides who may give which post:
a plain post by REGISTER_WORKERS, anything else by the key
`assign_office_posts`. The rule only holds while every write of
`Worker.specialization` and `Worker.system_role` passes through it, so this
reads the source and lists the functions that write either field, and fails on
one that neither calls the rule nor stands on the list below with its reason.

What counts as a write («Ж-15» D4 widened it, 19.12.2026):

- an attribute assignment to either field;
- `setattr(x, <field>, ...)`, and a `setattr` whose field name the scan cannot
  read (a variable): a name nobody can read is a write until shown not to be;
- `Worker(...)` naming either field, or splatting `**kwargs` into it;
- `.values(...)` naming either field as a keyword or as a key of a dict
  argument (a string or `Worker.<field>`), and any `.values(...)` hung on
  `update(Worker)` / `insert(Worker)` that splats `**kwargs` or passes a dict
  the scan cannot read;
- a string of SQL that updates or inserts either column of `workers`.

What counts as asking: a call of `assert_post_grant`, or of
`post_grant_refusal` whose answer is used. A `post_grant_refusal(...)` standing
alone as a statement throws the answer away and asks nothing.

Where it reads: `services/`, `api/`, `core/` and `auth_bot.py` under Backend,
and the repository's `scripts/` when the checkout has it (CI runs from a full
clone; the backend image does not carry the folder, and there the scripts part
is skipped, never passed in silence; under CI=true a missing folder fails).

A new writer fails here until it asks the rule, or until somebody writes down
why it need not.
"""

import ast
import os
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
SCRIPTS = BACKEND.parent / "scripts"
FIELDS = frozenset({"specialization", "system_role"})
# The calls that ARE the rule.
GATES = frozenset({"post_grant_refusal", "assert_post_grant"})
# A gate whose answer is the refusal, so ignoring that answer asks nothing.
ANSWERING_GATES = frozenset({"post_grant_refusal"})
SQL_WRITE = re.compile(
    r"\b(?:update\s+workers\b[^;]*?\bset\b|insert\s+into\s+workers\b)[^;]*?"
    r"\b(?:system_role|specialization)\b",
    re.IGNORECASE | re.DOTALL,
)

# (path relative to Backend/, or "../scripts/..." for the repository's scripts,
# function name) -> why it may write without calling the rule itself. Each
# reason names the caller that asks it, or why no person's rights move.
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
    # «Ж-15» D4: the setattr calls with a field from a variable, each read.
    ("services/self_profile.py", "update_own_contacts"): (
        "setattr(worker, field) over the literal pair («phone», «email») only"
    ),
    ("services/worker_merge.py", "_fill_card_gaps"): (
        "setattr over worker_merge._GAP_FIELDS (phone, e-mail), which "
        "test_the_merge_fills_no_post_or_bundle holds free of both fields"
    ),
    ("services/battery_import.py", "apply"): "setattr on a BatteryConfig card, never a person",
    ("services/battery_norms.py", "set_norm"): "setattr on a BatteryConfig card, never a person",
    ("services/device_admin.py", "attach_printer_device"): (
        "setattr of the roll geometry on a printer card, never a person"
    ),
    ("services/export_settings.py", "set_schedule"): "setattr on the export settings row",
    ("services/hik_settings.py", "set_settings"): "setattr on the Hik settings row",
    ("services/hik_sync.py", "_claim"): (
        "setattr of «hik_code» or «hik_person_id» (its four callers) on a HikPerson row"
    ),
    ("services/hik_sync.py", "_desired_walk"): "setattr of a counter on the run's report",
    ("services/model_jobs.py", "receive_upload"): "setattr of the owner id on a CatalogMediaJob",
    ("services/order_service.py", "update_order"): "setattr of the route columns on an order",
    ("services/printer_admin_service.py", "update_printer"): "setattr on a printer row",
    ("services/role_service.py", "update_role"): (
        "setattr of «is_management» or «long_session» on a Role (the bundle "
        "dictionary, behind MANAGE_SYSTEM and the rank checks of update_role)"
    ),
    ("../scripts/e2e_seed.py", "seed"): (
        "seeds the e2e stack's own database and refuses any DATABASE_URL not "
        "naming prometheya_e2e"
    ),
    ("../scripts/worker_guide/stand_seed.py", "seed"): (
        "seeds a throwaway screenshot stand and refuses any database not ending in _pg5b"
    ),
}
# Whole files, with the reason no person's post or bundle on the plant can move.
ALLOWED_FILES: dict[str, str] = {
    "../scripts/check_migration_repairs.py": (
        "fills a scratch database with damage for the migrations to repair and "
        "drops it at the end; never the plant's"
    ),
}


def _name(call: ast.Call) -> str | None:
    callee = call.func
    return callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", None)


def _names_a_field(key: ast.AST | None) -> bool:
    """A dict key that is one of the two fields: «"system_role"» or «Worker.system_role»."""
    if isinstance(key, ast.Constant):
        return key.value in FIELDS
    return isinstance(key, ast.Attribute) and key.attr in FIELDS


def _on_worker_table(call: ast.Call) -> bool:
    """Whether a `.values(...)` hangs on `update(Worker)` or `insert(Worker)`."""
    node: ast.AST | None = call.func.value if isinstance(call.func, ast.Attribute) else None
    while node is not None:
        if isinstance(node, ast.Call):
            if (
                _name(node) in {"update", "insert"}
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "Worker"
            ):
                return True
            node = node.func.value if isinstance(node.func, ast.Attribute) else None
        elif isinstance(node, ast.Attribute):
            node = node.value
        else:
            return False
    return False


def _writes(node: ast.AST) -> bool:
    """Whether this node writes one of the two fields of a person."""
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Attribute) and part.attr in FIELDS:
                    return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(SQL_WRITE.search(node.value))
    if not isinstance(node, ast.Call):
        return False
    name = _name(node)
    if name == "setattr" and isinstance(node.func, ast.Name) and len(node.args) >= 2:
        field = node.args[1]
        # A field name the scan cannot read is treated as a write.
        return not isinstance(field, ast.Constant) or field.value in FIELDS
    if name == "Worker" and any(kw.arg in FIELDS or kw.arg is None for kw in node.keywords):
        return True
    if name == "values":
        if any(kw.arg in FIELDS for kw in node.keywords):
            return True
        for arg in node.args:
            if isinstance(arg, ast.Dict):
                if any(_names_a_field(key) for key in arg.keys):
                    return True
                # `{**changes}` or a key computed at run time on the workers table.
                if _on_worker_table(node) and any(
                    key is None or not isinstance(key, (ast.Constant, ast.Attribute))
                    for key in arg.keys
                ):
                    return True
            elif _on_worker_table(node) and not isinstance(arg, ast.Constant):
                return True
        if _on_worker_table(node) and any(kw.arg is None for kw in node.keywords):
            return True
    return False


def _calls_gate(func: ast.AST) -> bool:
    """Whether `func` asks the rule: a call of a gate whose answer is not thrown away."""
    discarded = {
        id(stmt.value)
        for stmt in ast.walk(func)
        if isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Call)
        and _name(stmt.value) in ANSWERING_GATES
    }
    return any(
        isinstance(node, ast.Call) and _name(node) in GATES and id(node) not in discarded
        for node in ast.walk(func)
    )


def _sources() -> list[tuple[str, Path]]:
    """Every file the scan reads, with the key it is listed under."""
    found: list[tuple[str, Path]] = []
    for folder in ("services", "api", "core"):
        for path in sorted((BACKEND / folder).rglob("*.py")):
            found.append((path.relative_to(BACKEND).as_posix(), path))
    found.append(("auth_bot.py", BACKEND / "auth_bot.py"))
    if SCRIPTS.is_dir():
        for path in sorted(SCRIPTS.rglob("*.py")):
            found.append(("../scripts/" + path.relative_to(SCRIPTS).as_posix(), path))
    return found


def _writers() -> dict[tuple[str, str], bool]:
    """Every function that writes a field -> whether it calls the rule.

    Module-level code (a script's body outside any function) is judged as the
    function «<module>».
    """
    found: dict[tuple[str, str], bool] = {}
    for rel, path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            own = [node for node in ast.walk(func) if _writes(node) and _innermost(func, node)]
            if own:
                found[(rel, func.name)] = _calls_gate(func)
        top = [node for node in ast.walk(tree) if _writes(node) and _innermost(tree, node)]
        if top:
            found[(rel, "<module>")] = _calls_gate(tree)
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


def _exempt(key: tuple[str, str]) -> bool:
    return key in ALLOWED or key[0] in ALLOWED_FILES


def test_every_writer_of_a_post_or_a_bundle_asks_the_rule():
    unchecked = sorted(key for key, gated in _writers().items() if not gated and not _exempt(key))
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
    scanned = {rel for rel, _ in _sources()}
    stale = sorted(
        key for key in ALLOWED if key not in writers and (key[0] in scanned or key[0][:3] != "../")
    )
    assert not stale, f"ALLOWED names functions that no longer write: {stale}"
    files = {rel for rel, _ in writers}
    stale_files = sorted(
        rel for rel in ALLOWED_FILES if rel not in files and SCRIPTS.is_dir()
    )
    assert not stale_files, f"ALLOWED_FILES names files that no longer write: {stale_files}"


def test_the_merge_fills_no_post_or_bundle():
    """`_fill_card_gaps` is allowed on this list only while its fields are contacts."""
    from services import worker_merge

    assert FIELDS.isdisjoint(name for name, _label in worker_merge._GAP_FIELDS)


def test_the_repository_scripts_are_read_where_the_checkout_has_them():
    """CI runs from a full clone, so there the folder must be found; the backend
    image carries no `scripts/`, and there this part is skipped in the open."""
    if not SCRIPTS.is_dir():
        if os.environ.get("CI") == "true":
            pytest.fail(f"CI=true and the repository's scripts are not at {SCRIPTS}")
        pytest.skip("no repository scripts/ beside Backend/ in this checkout")
    read = [rel for rel, _ in _sources() if rel.startswith("../scripts/")]
    assert "../scripts/e2e_seed.py" in read


# --- the scan's own grammar: each shape it must see ---------------------------


def _judge(source: str) -> dict[str, bool]:
    tree = ast.parse(source)
    found: dict[str, bool] = {}
    for func in ast.walk(tree):
        if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_writes(node) and _innermost(func, node) for node in ast.walk(func)):
                found[func.name] = _calls_gate(func)
    return found


@pytest.mark.parametrize(
    "body",
    [
        "w.system_role = 'x'",
        "setattr(w, 'specialization', x)",
        "setattr(w, field, x)",
        "Worker(full_name='a', system_role='x')",
        "Worker(**fields)",
        "update(Worker).values(specialization=x)",
        "update(Worker).values({'system_role': x})",
        "update(Worker).values({Worker.system_role: x})",
        "update(Worker).where(Worker.id == 1).values(**changes)",
        "update(Worker).values(changes)",
        "text('UPDATE workers SET system_role = :r WHERE id = :i')",
        "text('INSERT INTO workers (full_name, specialization) VALUES (:n, :s)')",
    ],
)
def test_the_scan_sees_every_shape_of_a_write(body):
    assert _judge(f"def door(w, x, field, fields, changes):\n    {body}\n") == {"door": False}


@pytest.mark.parametrize(
    "body",
    [
        "setattr(w, 'phone', x)",
        "Worker(full_name='a')",
        "update(Shift).values(**changes)",
        "update(Worker).values(phone=x)",
        "text('UPDATE workers SET phone = :p')",
        "text('SELECT system_role FROM workers')",
    ],
)
def test_the_scan_leaves_other_writes_alone(body):
    assert _judge(f"def door(w, x, changes):\n    {body}\n") == {}


def test_an_answer_thrown_away_asks_nothing():
    thrown = "def door(a, w):\n    post_grant_refusal(a, w, new_post=None, new_role='x')\n"
    thrown += "    w.system_role = 'x'\n"
    used = "def door(a, w):\n    refusal = post_grant_refusal(a, w, new_post=None, new_role='x')\n"
    used += "    if refusal:\n        raise ValueError(refusal)\n    w.system_role = 'x'\n"
    asserted = "def door(a, w):\n    assert_post_grant(a, w, new_post=None, new_role='x')\n"
    asserted += "    w.system_role = 'x'\n"
    assert _judge(thrown) == {"door": False}
    assert _judge(used) == {"door": True}
    assert _judge(asserted) == {"door": True}
