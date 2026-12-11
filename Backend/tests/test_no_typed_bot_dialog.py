"""No shipped text may send a person to type their number and password in the bot.

Since «СК-53» the bot takes no password at all: a management account binds
Telegram by the button the sign-in form gives after the password is checked.
The old dialog («бот запитає ваш табельний номер», then the password) lived in
a dozen strings across the backend and the frontend, and one left behind sends
a person to a chat that will never ask them anything. The one sentence now is
«увійдіть на сайті з новим паролем - сайт дасть кнопку Telegram».

Tests, migrations and `data/changes.json` are history and stay as written.
"""

import re
from pathlib import Path

import pytest

# The retired instruction, in the forms it shipped in.
RETIRED = re.compile(
    r"введіть\s+табельний\s+номер\s+і\s+пароль"
    r"|табельний\s+номер\s+і\s+новий\s+пароль"
    r"|запитає\s+(?:ваш\s+)?табельний\s+номер"
    r"|бот\s+запитає",
    re.IGNORECASE,
)


def _repo_root() -> Path | None:
    """The checkout, or None when pytest runs inside the backend image without it."""
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


def _backend_sources(backend: Path) -> list[Path]:
    skip_dirs = {"tests", "__pycache__", "node_modules", ".venv", "venv"}
    found = []
    for path in backend.rglob("*.py"):
        parts = set(path.relative_to(backend).parts[:-1])
        if parts & skip_dirs:
            continue
        if path.relative_to(backend).as_posix().startswith("alembic/versions/"):
            continue
        found.append(path)
    return found


def _frontend_sources(src: Path) -> list[Path]:
    found = []
    for pattern in ("*.ts", "*.tsx"):
        for path in src.rglob(pattern):
            if "node_modules" in path.parts or ".test." in path.name:
                continue
            found.append(path)
    return found


def test_no_shipped_string_sends_a_person_to_type_in_the_bot():
    root = _repo_root()
    backend = Path(__file__).resolve().parents[1]
    sources = _backend_sources(backend)
    if root is not None and (root / "Frontend" / "src").is_dir():
        sources += _frontend_sources(root / "Frontend" / "src")
    assert sources, "nothing to read: the walk found no sources"

    hits = []
    for path in sources:
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if RETIRED.search(line):
                hits.append(f"{path.as_posix()}:{number}: {line.strip()}")
    assert not hits, "the retired bot dialog is still shipped:\n" + "\n".join(hits)


@pytest.mark.parametrize(
    "line",
    [
        "Після цього бот запитає ваш табельний номер.",
        "Введіть табельний номер і пароль у бота.",
        "надішліть табельний номер і новий пароль",
    ],
)
def test_the_pattern_catches_the_forms_that_shipped(line):
    assert RETIRED.search(line)


def test_the_new_sentence_passes():
    assert not RETIRED.search("Увійдіть на сайті з новим паролем - сайт дасть кнопку Telegram.")
