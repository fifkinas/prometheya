"""`docs/CODEMAP.md` is the index every session reads first, so it must be true.

The global working rule says to read the code map before walking the files.
A map that has drifted is worse than no map: it sends a reader to a module
that was renamed, and it stays silent about the one that was added. Nothing
generates this file -- it is written by hand, because a generated list of
names carries no responsibilities -- so this is what keeps it honest.

Two directions, both of them defects when they fail: a module on disk that
the map does not name, and a name in the map that is no longer on disk.
"""

import ast
import re
from pathlib import Path

import pytest

CODEMAP = "docs/CODEMAP.md"

# Every entry is a list item whose first backticked token is the path.
_ENTRY = re.compile(r"^\s*[-*]\s+`([^`]+)`(?P<rest>.*)$")
_NAME = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`")

# Package markers and the app's own entry points. `__init__.py` names nothing a
# reader would look up, and `main.py` is named in CLAUDE.md itself.
_NOT_A_MODULE = {"__init__.py"}


def _repo_root() -> Path | None:
    """The checkout, or None when pytest runs inside the backend image.

    The image carries no `docs/` and no `Frontend/` (`.dockerignore`), so this
    file has nothing to check there -- exactly as the frontend-mirror gate in
    `test_battery_article.py` is skipped for the same reason.
    """
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


def _mapped_paths(root: Path) -> set[str]:
    text = (root / CODEMAP).read_text(encoding="utf-8")
    return {m.group(1).rstrip("/") for line in text.splitlines() if (m := _ENTRY.match(line))}


def _python_modules(root: Path, folder: str) -> set[str]:
    return {
        f"{folder}/{path.name}"
        for path in (root / folder).glob("*.py")
        if path.name not in _NOT_A_MODULE
    }


@pytest.fixture(scope="module")
def mapped() -> set[str]:
    root = _repo_root()
    if root is None:
        pytest.skip("docs/ is not in the backend image -- run pytest from a checkout")
    if not (root / CODEMAP).is_file():
        pytest.fail(f"{CODEMAP} is missing, and CLAUDE.md tells every session to read it first")
    return _mapped_paths(root)


@pytest.mark.parametrize(
    "folder",
    ["Backend/api/routers", "Backend/services", "Backend/core"],
)
def test_every_backend_module_is_on_the_map(folder, mapped):
    """A module nobody can find gets reimplemented beside the one that exists."""
    root = _repo_root()
    assert root is not None
    missing = sorted(_python_modules(root, folder) - mapped)

    assert not missing, (
        f"{len(missing)} module(s) under {folder}/ are not in {CODEMAP}: "
        f"{', '.join(missing)}. Add one line each: path, what it owns, "
        "the two or three functions a caller looks for."
    )


def test_every_frontend_feature_folder_is_on_the_map(mapped):
    """A feature folder is a screen somebody uses; none may be invisible."""
    root = _repo_root()
    assert root is not None
    features = root / "Frontend" / "src" / "features"
    if not features.is_dir():
        pytest.skip("the frontend is not in the backend image -- run pytest from a checkout")

    missing = sorted(
        item
        for path in features.iterdir()
        if path.is_dir() and (item := f"Frontend/src/features/{path.name}") not in mapped
    )

    assert not missing, (
        f"{len(missing)} feature folder(s) are not in {CODEMAP}: {', '.join(missing)}. "
        "Say which role sees the screen -- that is the most useful fact about it."
    )


def test_the_map_names_nothing_that_is_gone(mapped):
    """The other direction, and the one a rename breaks.

    A stale row does not fail any build; it just sends the next reader to a
    file that is not there, which is the cost this whole file exists to avoid.
    """
    root = _repo_root()
    assert root is not None

    stale = sorted(
        path
        for path in mapped
        if path.startswith(("Backend/", "Frontend/", "scripts/", "docs/", "alembic/"))
        and not (root / path).exists()
    )

    assert not stale, (
        f"{CODEMAP} names {len(stale)} path(s) that no longer exist: {', '.join(stale)}. "
        "A rename updates the map in the same commit."
    )


def _top_level_names(path: Path) -> set[str]:
    """What a caller could import from this module, by reading it, not running it.

    `ast` rather than `import`: half of these modules open a database or a
    socket at import time, and a map check may not need the app to start.
    """
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def test_every_name_the_map_promises_exists():
    """The half of a line that sends a reader to a symbol, not just a file.

    A path that still exists after a rename is the quiet failure: the module
    is there, the function the map named is not, and the reader concludes the
    map is describing something else.
    """
    root = _repo_root()
    if root is None:
        pytest.skip("docs/ is not in the backend image -- run pytest from a checkout")

    wrong: list[str] = []
    for line in (root / CODEMAP).read_text(encoding="utf-8").splitlines():
        entry = _ENTRY.match(line)
        if entry is None:
            continue
        path = entry.group(1)
        if not (path.startswith("Backend/") and path.endswith(".py")):
            continue
        if not (root / path).is_file():
            # A path that is gone is the staleness test's finding, and saying
            # it twice buries the one message that names the repair.
            continue
        available = _top_level_names(root / path)
        wrong += [
            f"{path} -> {name}"
            for name in _NAME.findall(entry.group("rest"))
            if name not in available
        ]

    assert not wrong, (
        f"{CODEMAP} names {len(wrong)} symbol(s) that are not defined where it says: "
        f"{', '.join(wrong)}. Name what is there, or name nothing."
    )
