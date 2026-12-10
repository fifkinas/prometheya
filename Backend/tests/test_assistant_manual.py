"""The assistant's manual names only what is really on screen («ПМ-1a» D2, D3).

The manual (`data/assistant/manual/*.md`) goes whole into the assistant's
prompt; an answer built on it tells a person which button to press. A label
the panel no longer shows sends the person looking for a button that is not
there, and a route the panel does not have becomes a dead «Відкрити» button
(the frontend refuses it, so it would be drawn as text). Two checks:

- every «label» quoted in an article is a string in `Frontend/src` — a string
  literal or JSX text, outside tests;
- every `[[section/tab]]` and «Відкрити: section/tab» names a key of
  `data/assistant/routes.json`, the map the frontend derives from
  `sections.ts` (`assistantRoutes.test.ts` keeps the two equal).

The first needs the checkout; the backend image carries no `Frontend/`, so it is
skipped there, as `test_codemap.py` is.
"""

import json
import re
from pathlib import Path

import pytest

from services import assistant

_QUOTED = re.compile(r"«([^«»]+)»")
_ROUTE = re.compile(r"\[\[([^\]]+)\]\]|Відкрити:\s*([a-z]+/[a-z]+)")


def _articles() -> list[Path]:
    return sorted(assistant.MANUAL_DIR.glob("*.md"))


def _frontend_src() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            src = candidate / "Frontend" / "src"
            return src if src.is_dir() else None
    return None


def _sources(src: Path) -> str:
    """Every non-test .ts/.tsx file of the frontend, joined."""
    parts = []
    for path in sorted(src.rglob("*.ts*")):
        if path.suffix not in {".ts", ".tsx"} or ".test." in path.name:
            continue
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _shown(label: str, sources: str) -> bool:
    """The label as a whole string literal or JSX text, not inside a word."""
    before = r"(?:['\"`]|>\s*|^\s*)"
    after = r"(?:['\"`]|\s*<|\s*$)"
    return re.search(before + re.escape(label) + after, sources, re.MULTILINE) is not None


def test_the_manual_exists_and_is_ukrainian_markdown() -> None:
    articles = _articles()
    assert articles, "data/assistant/manual/ has no articles"
    for path in articles:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# "), f"{path.name}: an article opens with its title"
        assert "docs/" not in text, f"{path.name}: developer docs stay out of the manual"


def test_every_route_in_the_manual_is_on_the_map() -> None:
    routes = json.loads(assistant.ROUTES_FILE.read_text(encoding="utf-8"))
    unknown = [
        f"{path.name}: {match.group(1) or match.group(2)}"
        for path in _articles()
        for match in _ROUTE.finditer(path.read_text(encoding="utf-8"))
        if (match.group(1) or match.group(2)) not in routes
    ]
    assert not unknown, f"routes not in routes.json: {unknown}"


def test_every_quoted_label_is_on_screen() -> None:
    src = _frontend_src()
    if src is None:
        pytest.skip("no Frontend/ beside the backend (inside the image)")
    sources = _sources(src)
    missing = sorted(
        {
            f"{path.name}: «{label}»"
            for path in _articles()
            for label in _QUOTED.findall(path.read_text(encoding="utf-8"))
            if not _shown(label, sources)
        }
    )
    assert not missing, f"labels the frontend does not show: {missing}"
