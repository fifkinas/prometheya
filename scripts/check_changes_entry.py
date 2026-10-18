"""Warn when a deploy carries code without a «Нововведення» entry («Ю», decision 9).

    python scripts/check_changes_entry.py --before <sha> [--head <sha>]

Run by the language gate on a `main` push, with `github.event.before`: if the
push touches the product -- `Backend/` or `Frontend/src/`, tests, docs and the
list itself excluded -- and `Backend/data/changes.json` holds no more entries
than it did before the push, it prints ONE GitHub warning line. It never
fails: a hotfix must never wait for a sentence. Anything it cannot work out
(a first push, a commit it cannot see) is said in one line and passes.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

CHANGES_FILE = "Backend/data/changes.json"
PRODUCT_ROOTS = ("Backend/", "Frontend/src/")
EXCLUDED_PARTS = ("/tests/", "/test/", "/__tests__/")
EXCLUDED_SUFFIXES = (".md", ".test.ts", ".test.tsx")


def is_product(path: str) -> bool:
    """A file whose change a person on the plant could notice."""
    if path == CHANGES_FILE or not path.startswith(PRODUCT_ROOTS):
        return False
    name = path.rsplit("/", 1)[-1]
    if name.startswith("test_") or name == "conftest.py":
        return False
    if path.startswith("Backend/tests/") or any(part in path for part in EXCLUDED_PARTS):
        return False
    return not path.endswith(EXCLUDED_SUFFIXES)


def missing_entry(changed: list[str], before_count: int, head_count: int) -> list[str]:
    """The product files of a push that added no entry; empty when all is well."""
    if head_count > before_count:
        return []
    return [path for path in changed if is_product(path)]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def _count(commit: str) -> int:
    try:
        raw = _git("show", f"{commit}:{CHANGES_FILE}")
    except subprocess.CalledProcessError:
        return 0  # the file did not exist yet
    data = json.loads(raw)
    return len(data) if isinstance(data, list) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--before", default="")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)

    before = args.before.strip()
    if not before or set(before) == {"0"}:
        print("check_changes_entry: no previous commit to compare with; skipped")
        return 0
    try:
        _git("cat-file", "-e", f"{before}^{{commit}}")
        changed = _git("diff", "--name-only", before, args.head).split()
        missing = missing_entry(changed, _count(before), _count(args.head))
    except (subprocess.CalledProcessError, ValueError, OSError) as exc:
        print(f"check_changes_entry: could not compare with {before[:12]} ({exc}); skipped")
        return 0

    if missing:
        shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
        print(
            f"::warning title=No changes.json entry::This push changes {len(missing)} product "
            f"file(s) ({shown}) and adds no entry to {CHANGES_FILE} -- the director's "
            "list of changes will not mention it (docs/frontend.md, the changes section)."
        )
    else:
        print("check_changes_entry: the push carries its entry, or touches no product file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
