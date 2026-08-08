"""Fails if a comment is written in anything other than English.

CLAUDE.md opens with "read this before writing a single line": comments and
docstrings are English, and only what a factory worker sees is Ukrainian. That
was a document, not a rule, and it drifted to 878 comment lines across 98 files
before anyone counted. This is the rule.

What it allows, deliberately: Ukrainian **quoted** inside an English comment.
Naming the label a worker actually sees is the clearest way to describe it --

    # Fallback for a plain "Ні"
    # A single shared string put "Оберіть посаду" under the name field.

so text inside '...', "...", `...` or «...» is exempt. Everything else in a
comment must be English. String literals in code are never examined here: those
are the UI, and they are supposed to be Ukrainian.

    python scripts/check_comment_language.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOTS = [ROOT / "Backend", ROOT / "Frontend" / "src"]
SKIP_DIRS = {
    "venv", "venv_linux", "venv_windows", "env", "ENV", ".venv",
    "node_modules", "__pycache__", ".pytest_cache", ".git", "dist", "build",
}
EXTS = {".py", ".ts", ".tsx"}

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
# Quoted spans are exempt -- that is how a comment names a Ukrainian UI string.
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`|«[^»]*»")
# The comment syntax comes off first. A docstring's own \"\"\" would otherwise
# pair with the first real quote inside it and leave the quoted UI string bare.
OPENER = re.compile(r'^(\s*(?:#+|//+|/\*\*?|\*(?!/)|\{/\*|"""|\'\'\')\s*)')
CLOSER = re.compile(r'(\s*(?:\*/\}?|"""|\'\'\')\s*)$')


def prose(body: str) -> str:
    """The words of a comment: no comment syntax, no quoted UI strings."""
    body = OPENER.sub("", body)
    body = CLOSER.sub("", body)
    return QUOTED.sub("", body)


def scan_python(lines):
    """Yield (line index, comment start column) for every comment span."""
    doc_delim = None
    for i, line in enumerate(lines):
        if doc_delim is not None:
            yield i, len(line) - len(line.lstrip())
            if doc_delim in line:
                doc_delim = None
            continue

        stripped = line.lstrip()
        for delim in ('"""', "'''"):
            if stripped.startswith(delim) or stripped.startswith("r" + delim):
                rest = stripped[stripped.index(delim) + 3:]
                yield i, len(line) - len(stripped)
                if delim not in rest:
                    doc_delim = delim
                break
        else:
            quote = None
            j = 0
            while j < len(line):
                ch = line[j]
                if quote:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == quote:
                        quote = None
                elif ch in "\"'":
                    quote = ch
                elif ch == "#":
                    yield i, j
                    break
                j += 1


def scan_ts(lines):
    in_block = False
    for i, line in enumerate(lines):
        if in_block:
            yield i, len(line) - len(line.lstrip())
            if "*/" in line:
                in_block = False
            continue

        quote = None
        j = 0
        while j < len(line):
            ch = line[j]
            nxt = line[j + 1] if j + 1 < len(line) else ""
            if quote:
                if ch == "\\":
                    j += 2
                    continue
                if ch == quote:
                    quote = None
            elif ch in "\"'`":
                quote = ch
            elif ch == "/" and nxt == "/":
                yield i, j
                break
            elif ch == "/" and nxt == "*":
                yield i, j
                if "*/" not in line[j + 2:]:
                    in_block = True
                break
            j += 1


def offenders():
    found = []
    for root in ROOTS:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in EXTS:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue

            lines = path.read_text(encoding="utf-8").splitlines()
            spans = scan_python(lines) if path.suffix == ".py" else scan_ts(lines)
            for idx, col in spans:
                body = lines[idx][col:]
                if CYRILLIC.search(prose(body)):
                    rel = path.relative_to(ROOT).as_posix()
                    found.append((rel, idx + 1, body.strip()))
    return found


def main() -> int:
    found = offenders()
    if not found:
        print("OK: every comment is in English")
        return 0

    print(f"{len(found)} comment(s) are not in English.\n")
    print("Comments and docstrings are English (CLAUDE.md). Ukrainian belongs in")
    print("what a worker sees. To name a UI string inside a comment, quote it:")
    print('    # Fallback for a plain "Ні"\n')
    for rel, line, text in found:
        print(f"  {rel}:{line}: {text[:110]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
