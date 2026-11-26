"""A table is called a table in every sentence the server says («Я-21», plan P-161 D6).

The same table used to be a table, a workplace and a station in three
places, and a refusal about "the station" left a person guessing whether the
tablet, the PC or the table was meant. No string literal the server sends may
use either word any more; the radio keeps its station, which is a radio
station. Docstrings and comments explain the rule and are not read.

Pure source scan: no database, no fixtures.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

FORBIDDEN = re.compile(r"робоч[а-яіїєґ']*\s+місц|станці[яїюйє]|станцій", re.IGNORECASE)

# The radio's station is a radio station, not a table.
RADIO_FILES = {"api/routers/audio.py", "services/radio_service.py"}
RADIO_LINE = re.compile(r"radio|mpd|РАДІО", re.IGNORECASE)

# From Python 3.12 an f-string's text is its own token, not a STRING.
TEXT_TOKENS = {tokenize.STRING} | (
    {tokenize.FSTRING_MIDDLE} if hasattr(tokenize, "FSTRING_MIDDLE") else set()
)


def _sources() -> list[Path]:
    roots = [BACKEND / "api", BACKEND / "core", BACKEND / "services", BACKEND / "database"]
    files = [path for root in roots if root.exists() for path in root.rglob("*.py")]
    files += [BACKEND / name for name in ("main.py", "auth_bot.py", "websocket.py")]
    return [path for path in files if path.exists()]


def _offences(path: Path) -> list[str]:
    rel = path.relative_to(BACKEND).as_posix()
    if rel in RADIO_FILES:
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    found: list[str] = []
    previous = tokenize.NEWLINE
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        is_docstring = token.type == tokenize.STRING and previous in (
            tokenize.NEWLINE,
            tokenize.INDENT,
            tokenize.DEDENT,
            tokenize.NL,
        )
        if token.type not in (tokenize.NL, tokenize.COMMENT):
            previous = token.type
        if token.type not in TEXT_TOKENS or is_docstring:
            continue
        line = lines[token.start[0] - 1]
        if RADIO_LINE.search(line):
            continue
        if FORBIDDEN.search(token.string):
            found.append(f"{rel}:{token.start[0]}: {line.strip()}")
    return found


def test_no_server_sentence_says_workplace_or_station() -> None:
    offences = [line for path in _sources() for line in _offences(path)]
    assert offences == []


def test_the_pattern_catches_the_forms_that_shipped() -> None:
    for said in (
        "Ця станція приймає сканування лише із заводської мережі",
        "Станцію заблоковано",
        "Невідомий тип станції",
        "робоче місце",
    ):
        assert FORBIDDEN.search(said), said
    assert not FORBIDDEN.search("Цей стіл приймає сканування лише із заводської мережі")
