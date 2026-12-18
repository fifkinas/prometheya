"""No long dash in the text a person reads, on the server side (owner, 10.12.2026).

U+2014 and U+2013 are out of every sentence a worker, a foreman or the director
can see; the plain hyphen takes their place («9-19», « - »). The frontend has
had its check since the first pass of the sweep (`Frontend/src/test/long-dashes.test.ts`);
this is the server's half, from the second pass (18.12.2026). Three places:

- Every string token of every `.py` under `Backend/` outside `alembic/versions`
  (applied migrations are history) and `tests`: an `HTTPException` detail, a
  `CONSTRAINT_MESSAGES` line, a Telegram message, an Excel header, a label, a
  journal line, the assistant's instructions and the log lines are all string
  literals, so the tokenizer finds them where a grep could not tell a string
  from a comment. A docstring (the first statement of a module, class or
  function) is developer text and is left to the comment pass; so is every `#`
  comment. An f-string is read whole on 3.11 and by its literal pieces
  (`FSTRING_MIDDLE`) from 3.12 on; a string inside its braces is a string
  token of its own either way.
- Every string value of `Backend/data/changes.json` («Нововведення»).
- Every line of `Backend/data/assistant/manual/*.md`, which the assistant reads.

A `\\u2014` escape in a string that is not raw prints the same dash, so it
counts too. Code that has to READ a long dash from what people type spells it
by code point, `chr(0x2014)` (`core/person_match._HYPHENS`), or as a raw
regular expression escape. No allowlist.
"""

import ast
import io
import json
import re
import tokenize
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
CHANGES = BACKEND / "data" / "changes.json"
MANUAL = BACKEND / "data" / "assistant" / "manual"

DASH = re.compile("[\u2013\u2014]")
# The same two characters written as an escape, which a string that is not raw
# turns back into the dash.
ESCAPED_DASH = re.compile(r"\\(?:u201[34]|U0000201[34]|N\{(?:EM|EN) DASH\})", re.IGNORECASE)

# Where the literal pieces of an f-string (and a t-string) live from 3.12 on.
MIDDLE_TOKENS = {
    getattr(tokenize, name)
    for name in ("FSTRING_MIDDLE", "TSTRING_MIDDLE")
    if hasattr(tokenize, name)
}
START_TOKENS = {
    getattr(tokenize, name)
    for name in ("FSTRING_START", "TSTRING_START")
    if hasattr(tokenize, name)
}
END_TOKENS = {
    getattr(tokenize, name) for name in ("FSTRING_END", "TSTRING_END") if hasattr(tokenize, name)
}

# Not part of the source tree even when they sit under Backend/ on a machine.
SKIPPED_PARTS = {"tests", "__pycache__", "node_modules", "venv"}


def _docstring_spans(tree: ast.AST) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """(start, end) of every docstring: the first statement of a module, class or function."""
    spans = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            value = first.value
            assert value.end_lineno is not None and value.end_col_offset is not None
            spans.append(
                ((value.lineno, value.col_offset), (value.end_lineno, value.end_col_offset))
            )
    return spans


def _prefix(token_text: str) -> str:
    """The letters before a string token's first quote, lower-cased."""
    return token_text[: len(token_text) - len(token_text.lstrip("rRbBuUfFtT"))].lower()


def dash_lines_in_code(source: str) -> list[int]:
    """Every 1-based line where a string token that is not a docstring carries a long dash."""
    docs = _docstring_spans(ast.parse(source))
    found: set[int] = set()
    open_prefixes: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in START_TOKENS:
            open_prefixes.append(_prefix(token.string))
            continue
        if token.type in END_TOKENS:
            open_prefixes.pop()
            continue
        if token.type == tokenize.STRING:
            prefix = _prefix(token.string)
        elif token.type in MIDDLE_TOKENS:
            prefix = open_prefixes[-1] if open_prefixes else ""
        else:
            continue
        if any(start <= token.start < end for start, end in docs):
            continue
        text = token.string
        literal = DASH.search(text)
        escaped = None if ("r" in prefix or "b" in prefix) else ESCAPED_DASH.search(text)
        hit = literal or escaped
        if hit is not None:
            found.add(token.start[0] + text[: hit.start()].count("\n"))
    return sorted(found)


def dash_lines_in_json(source: str) -> list[int]:
    """Every 1-based line of a JSON document where a string value carries a long dash."""
    lines = []
    for match in re.finditer(r'"(?:[^"\\]|\\.)*"(\s*:)?', source):
        if match.group(1) is not None:
            continue  # a key, not a value
        value = json.loads(match.group(0))
        if DASH.search(value):
            lines.append(source.count("\n", 0, match.start()) + 1)
    return lines


def _server_sources():
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND)
        if relative.parts[0] in SKIPPED_PARTS or relative.parts[:2] == ("alembic", "versions"):
            continue
        if any(part in SKIPPED_PARTS or part.startswith(".") for part in relative.parts[:-1]):
            continue
        yield relative.as_posix(), path.read_text(encoding="utf-8")


def test_no_string_in_the_server_code_carries_a_long_dash():
    offences = [
        f"{name}:{line}"
        for name, source in _server_sources()
        if DASH.search(source) or ESCAPED_DASH.search(source)
        for line in dash_lines_in_code(source)
    ]
    assert offences == [], (
        'A string a person may read carries U+2014 or U+2013; write a plain "-" '
        "instead (to read the dash from input, spell it chr(0x2014)): "
        f"{offences}"
    )


def test_no_change_entry_carries_a_long_dash():
    offences = [
        f"data/changes.json:{line}"
        for line in dash_lines_in_json(CHANGES.read_text(encoding="utf-8"))
    ]
    assert offences == [], f'«Нововведення» carry a long dash; write a plain "-": {offences}'


def test_no_manual_page_carries_a_long_dash():
    pages = sorted(MANUAL.glob("*.md"))
    assert pages, "the assistant's manual has no pages to read"
    offences = [
        f"data/assistant/manual/{page.name}:{number}"
        for page in pages
        for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), start=1)
        if DASH.search(line)
    ]
    assert offences == [], (
        f'The assistant\'s manual carries a long dash; write a plain "-": {offences}'
    )


def test_the_check_reads_every_kind_of_string_and_nothing_else():
    em, en = chr(0x2014), chr(0x2013)
    sample = "\n".join(
        [
            f'"""Module docstring {em} developer text."""',  # 1: docstring, not read
            f'A = "Склад {em} залишки"',  # 2
            f"B = f'з {{A}} {en} {{A}} кінець'",  # 3: an f-string's literal piece
            f"C = f'{{A or \"{em}\"}}'",  # 4: a string inside the braces
            "D = 'escaped \\u2014 dash'",  # 5: an escape prints the dash
            "E = r'[\\u2013\\u2014-]'",  # 6: a raw regular expression does not
            f"# a comment {em} is the comment pass's",  # 7
            "F = chr(0x2014)",  # 8
            "def g():",  # 9
            f'    """Function docstring {en} not read."""',  # 10
            f'    return "9{en}19"',  # 11
            "class H:",  # 12
            f"    '''Class docstring {em}.'''",  # 13
            "    x = ('a', '''b",  # 14
            f"c {em}''')",  # 15: named by the line the dash is on, not where the token opens
            "I = 'plain - hyphen'",  # 16
        ]
    )
    assert dash_lines_in_code(sample) == [2, 3, 4, 5, 11, 15]

    document = "\n".join(
        ["[", "  {", f'    "text": "Склад {em} залишки",', f'    "key {em}": "ні"', "  }", "]"]
    )
    assert dash_lines_in_json(document) == [3]
