"""
Structural pins of `prestart.sh`, the backend's ENTRYPOINT («И-19»).

Until «И-19» a database revision the image did not have was answered with
`alembic stamp --purge <the first revision>` and a replay of every migration.
On a schema that already has them the replay dies at revision 5, the stamp
stays, and the container restarts for ever: a rollback after a deploy with a
migration stopped the plant instead of saving it.

What the script does in each state is proven on a real Postgres by
`scripts/check_prestart_states.py`, in the backend gate. These hold what that
answer stands on and a database cannot show: that nothing stamps past a schema
again, that the column the script asks about is the one a replay trips on, and
that a failed upgrade still leaves nothing behind. Read as text and through
`ast`; no database.
"""

import ast
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PRESTART = BACKEND / "prestart.sh"
VERSIONS = BACKEND / "alembic" / "versions"

# The revision a replay over an existing schema dies on.
REPLAY_DIES_AT = "b41d9e2c7a58"


# A line that prints and does nothing else: one quoted string, nothing run in it.
_ONLY_PRINTS = re.compile(r'echo "(?:[^"\\`$]|\\.|\$(?!\())*"')


def _commands() -> list[str]:
    """The script's lines without the comments and without what it only prints."""
    lines = [line.strip() for line in PRESTART.read_text(encoding="utf-8").splitlines()]
    return [
        line
        for line in lines
        if line and not line.startswith("#") and not _ONLY_PRINTS.fullmatch(line)
    ]


def _baseline() -> str:
    found = re.findall(r'^BASELINE_REV="([0-9a-f]+)"$', PRESTART.read_text(encoding="utf-8"), re.M)
    assert len(found) == 1, "BASELINE_REV is set once, as a plain literal"
    return found[0]


def _constant(tree: ast.Module, name: str) -> object:
    for node in tree.body:
        target: ast.expr | None = None
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == name and node.value is not None:
            return ast.literal_eval(node.value)
    raise AssertionError(f"no module-level {name}")


def test_the_script_stamps_the_first_revision_and_purges_nothing():
    """It may print `stamp --purge`, the repair a person runs; it never runs it."""
    stamps = [line for line in _commands() if re.search(r"\balembic\s+stamp\b", line)]
    assert stamps == ['alembic stamp "$BASELINE_REV"']
    assert not [line for line in _commands() if "--purge" in line]


def test_the_stamped_revision_is_the_root_of_the_chain():
    roots = []
    for path in VERSIONS.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _constant(tree, "down_revision") is None:
            roots.append(_constant(tree, "revision"))
    assert roots == [_baseline()]


def test_the_sentinel_is_the_column_a_replay_dies_on():
    """
    A lost stamp is told from an old database by one column. It has to be made
    by the revision the replay trips on and still be there at head: dropped or
    renamed later, every lost stamp would read as an old database again.
    """
    from database.models import Base

    found = re.findall(
        r'^SENTINEL = \("(\w+)", "(\w+)"\)$', PRESTART.read_text(encoding="utf-8"), re.M
    )
    assert len(found) == 1, "the classifier names its sentinel once, as SENTINEL = (table, column)"
    table, column = found[0]
    assert (table, column) == ("material_transactions", "shift_id")
    assert column in Base.metadata.tables[table].columns

    (revision,) = VERSIONS.glob(f"{REPLAY_DIES_AT}_*.py")
    added = [
        (call.args[0].value, call.args[1].args[0].value)
        for call in ast.walk(ast.parse(revision.read_text(encoding="utf-8")))
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "add_column"
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[1], ast.Call)
        and isinstance(call.args[1].args[0], ast.Constant)
    ]
    assert added == [(table, column)]


def test_the_whole_upgrade_is_one_transaction():
    """
    «Nothing of it is applied» and the clean rollback of a failed migration
    both stand on this. A migration that commits half way breaks them in silence.
    """
    committing = [
        path.name
        for path in VERSIONS.glob("*.py")
        if "autocommit_block" in path.read_text(encoding="utf-8")
    ]
    assert committing == []
    env = (BACKEND / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "transaction_per_migration" not in env


def test_the_last_line_starts_the_application():
    assert PRESTART.read_text(encoding="utf-8").rstrip().splitlines()[-1] == 'exec "$@"'


def test_asking_for_the_head_cannot_end_the_script():
    """
    Under `set -e` a plain `H=$(alembic heads)` ends the script when alembic
    fails, and the branch that asks is the one where the application must start.
    """
    asking = [line for line in _commands() if re.search(r"\balembic\s+heads\b", line)]
    assert asking, "the lost-stamp branch reads this image's head"
    assert [line for line in asking if "||" not in line] == []
