"""Fails if developer-facing text is written in anything other than English.

CLAUDE.md opens with "read this before writing a single line": comments and
docstrings are English, and only what a factory worker sees is Ukrainian. That
was a document, not a rule, and it drifted to 878 comment lines across 98 files
before anyone counted. This is the rule.

Two things are checked.

**Comments and docstrings.** Ukrainian **quoted** inside an English comment is
allowed on purpose -- naming the label a worker actually sees is the clearest way
to describe it --

    # Fallback for a plain "Ні"
    # A single shared string put "Оберіть посаду" under the name field.

so text inside '...', "...", `...` or «...» is exempt. Ordinary string literals
in code are never examined: those are the UI, and they are supposed to be
Ukrainian.

**Test names**, i.e. the description passed to `describe`/`it`/`test` in a
`*.test.ts(x)` file. Those are string literals, so the comment rule cannot see
them -- and 76 of them were Ukrainian while the check reported everything clean.
A test name is read by whoever is looking at a failing CI run and by nobody else,
which makes it developer-facing text like any comment. Ukrainian *inside* a test
still stays Ukrainian: `getByText('ЗМІНУ ЗАКРИТО')` is asserting real UI.

    python scripts/check_comment_language.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROOTS = [
    ROOT / "Backend", ROOT / "Frontend" / "src", ROOT / "Frontend" / "e2e", ROOT / "scripts",
    # The tablet's own shell («Т-14a»): Kotlin and its Gradle scripts take the
    # C-style scanner (`//`, `/* */`, KDoc); the manifest and resources take the
    # XML one. String literals there are the UI, Ukrainian, and never examined.
    ROOT / "kiosk-android",
]
SKIP_DIRS = {
    "venv", "venv_linux", "venv_windows", "env", "ENV", ".venv",
    "node_modules", "__pycache__", ".pytest_cache", ".git", "dist", "build", ".gradle",
}
EXTS = {".py", ".ts", ".tsx", ".kt", ".kts", ".xml"}

# The infrastructure files, checked individually rather than by walking a tree.
#
# The first sweep covered .py/.ts/.tsx and stopped there, which left the files
# somebody reads at three in the morning when a deploy has failed -- and four of
# them were in *Russian*, which the policy rules out entirely. They are listed by
# name because they are few, they never move, and a glob over the repo root would
# drag in every stray config.
#
# Not listed, on purpose: Frontend/index.html and public/manifest.json (the app
# name and page title, which a worker sees, so Ukrainian), and the .md documents
# (prose, where the quoting convention already covers naming a UI string).
# The `echo` lines in deploy.sh and deploy.yml also stay Ukrainian -- they are
# progress output for whoever is deploying the factory and watching it happen,
# not log output. Only the `#` comments in those files are checked.
INFRA_FILES = [
    ".gitattributes",
    ".gitignore",
    "docker-compose.yml",
    "docker-compose.staging.yml",
    "docker-compose.e2e.yml",
    "docker-compose.standby.yml",
    "deploy.sh",
    ".github/workflows/deploy.yml",
    "Backend/.gitignore",
    "Frontend/.gitignore",
    "Backend/.dockerignore",
    "Backend/Dockerfile",
    "Backend/prestart.sh",
    "Backend/pytest.ini",
    "Backend/requirements.txt",
    "Backend/requirements-dev.txt",
    "Frontend/Dockerfile",
    "Frontend/nginx.conf",
    "Frontend/nginx-ssl.conf",
    "Frontend/start-nginx.sh",
    "Frontend/.npmrc",
    "Frontend/tsconfig.json",
    "Frontend/tsconfig.app.json",
    "Frontend/tsconfig.node.json",
    "Frontend/tsconfig.test.json",
    # Build configs sit outside Frontend/src, so the tree walk never saw them —
    # and that is exactly where Ukrainian (and one Russian) comment blocks hid.
    "Frontend/vite.config.ts",
    "Frontend/vitest.config.ts",
    "Frontend/eslint.config.js",
    "Frontend/postcss.config.js",
    ".github/workflows/pr.yml",
    ".pre-commit-config.yaml",
    # The warm standby («И-2b»): its log lines are Ukrainian, its comments are not.
    "scripts/standby/serve.sh",
    "scripts/standby/lib.sh",
    "scripts/standby/pull.sh",
    "scripts/standby/rehearse.sh",
    "scripts/standby/failover.sh",
    "scripts/standby/standby.conf.example",
    # The plant server's cable cutover and its Wi-Fi fallback («И-11a»).
    "scripts/server/to_cable.sh",
    "scripts/server/50-prometheya-uplink",
    # The tablet shell's CI job and its build settings («Т-14a»).
    ".github/workflows/kiosk-android.yml",
    "kiosk-android/.gitignore",
    "kiosk-android/.gitattributes",
    "kiosk-android/gradle.properties",
    # The shell's emulator smoke («Т-14e»).
    "scripts/station-tablet/emulator_smoke.sh",
]
# Which scanner each one needs: `#` comments for shell/YAML/Dockerfile/ini, and
# the C-style ones for the tsconfigs, which are JSON-with-comments.
HASH_SYNTAX = {".sh", ".yml", ".yaml", ".ini", ".conf", ".example", ".properties", ""}

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
# Quoted spans are exempt -- that is how a comment names a Ukrainian UI string.
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`|«[^»]*»")
# The comment syntax comes off first. A docstring's own \"\"\" would otherwise
# pair with the first real quote inside it and leave the quoted UI string bare.
OPENER = re.compile(r'^(\s*(?:#+|//+|/\*\*?|\*(?!/)|\{/\*|"""|\'\'\')\s*)')
CLOSER = re.compile(r'(\s*(?:\*/\}?|"""|\'\'\')\s*)$')

TEST_FILE = re.compile(r"\.test\.tsx?$")
# The description passed to describe/it/test, and only that: the first argument,
# on the same line as the call. Deliberately narrow -- Ukrainian strings *inside*
# a test are the UI being asserted and must stay Ukrainian.
TEST_NAME = re.compile(
    r"""^\s*(?:describe|it|test)(?:\.\w+)?\(\s*(?P<q>['"`])(?P<name>(?:\\.|(?!\1).)*)\1"""
)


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


def scan_hash(lines):
    """`#` comments in a shell script, Dockerfile, YAML or ini file.

    Quote-aware, so a `#` inside a value is not mistaken for a comment, and it
    finds trailing comments as well as whole-line ones -- docker-compose had
    several of the trailing kind, in Russian.
    """
    for i, line in enumerate(lines):
        quote = None
        for j, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                yield i, j
                break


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


def scan_xml(lines):
    """`<!-- ... -->` comments, single- or multi-line.

    Element text is never examined: in res/values it is what the tablet shows,
    and Ukrainian. The caller cuts each span at its `-->`, so text after a
    comment on the same line stays unread.
    """
    in_comment = False
    for i, line in enumerate(lines):
        if in_comment:
            yield i, len(line) - len(line.lstrip())
            if "-->" in line:
                in_comment = False
            continue
        j = line.find("<!--")
        if j >= 0:
            yield i, j
            if "-->" not in line[j + 4:]:
                in_comment = True


def scanner_for(suffix):
    if suffix == ".py":
        return scan_python
    if suffix == ".xml":
        return scan_xml
    return scan_ts


def comment_body(line, col, suffix):
    body = line[col:]
    if suffix == ".xml":
        body = body.replace("<!--", "", 1).split("-->", 1)[0]
    return body


def offenders():
    found = []
    for root in ROOTS:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in EXTS:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue

            lines = path.read_text(encoding="utf-8").splitlines()
            for idx, col in scanner_for(path.suffix)(lines):
                body = comment_body(lines[idx], col, path.suffix)
                if CYRILLIC.search(prose(body)):
                    rel = path.relative_to(ROOT).as_posix()
                    found.append(("comment", rel, idx + 1, body.strip()))

            if TEST_FILE.search(path.name):
                rel = path.relative_to(ROOT).as_posix()
                for idx, line in enumerate(lines):
                    match = TEST_NAME.match(line)
                    # Quoted spans are exempt here for the same reason as in a
                    # comment: `renders «Скасувати» beside the confirm button`
                    # names the string a worker sees, which is the clearest way
                    # to say what the test is about.
                    if match and CYRILLIC.search(QUOTED.sub("", match.group("name"))):
                        found.append(("test name", rel, idx + 1, line.strip()))

    for rel in INFRA_FILES:
        path = ROOT / rel
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        scan = scan_hash if path.suffix in HASH_SYNTAX else scan_ts
        for idx, col in scan(lines):
            body = lines[idx][col:]
            if CYRILLIC.search(prose(body)):
                found.append(("comment", rel, idx + 1, body.strip()))

    return found


def main() -> int:
    found = offenders()
    if not found:
        print("OK: every comment and test name is in English")
        return 0

    print(f"{len(found)} item(s) are not in English.\n")
    print("Comments, docstrings and test names are English (CLAUDE.md). Ukrainian")
    print("belongs in what a worker sees. To name a UI string in a comment, quote it:")
    print('    # Fallback for a plain "Ні"\n')
    for kind, rel, line, text in found:
        print(f"  {rel}:{line}: [{kind}] {text[:100]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
