#!/usr/bin/env python3
"""The workers' sheet must not go stale silently («ПГ-5», plan P-173 G10).

The paper sheet «Початок зміни за столом» (scripts/worker_sheet/sheet.html,
printed per table into docs/worker-sheets/) quotes the screen word for word.
scripts/worker_sheet/quotes.json lists every quoted sentence with the file
that holds it. This check fails when a sentence no longer stands in its file
(the screen was reworded) or no longer stands on the sheet (the sheet was
edited without its list), and names the repair.

No dependency; run from the repo root, beside check_comment_language.py:

    python scripts/check_worker_sheet.py

Text is compared after the same normalisation on both sides: HTML entities
decoded (JSX writes «зв&apos;язку»), the apostrophes «'» «’» «ʼ» made one,
Python's implicit string concatenation across lines joined, whitespace runs
collapsed. «…» in a quote is what the screen fills in: each piece around it
must stand in the file on its own (or the entry's explicit `parts`).
"""

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUOTES = ROOT / "scripts" / "worker_sheet" / "quotes.json"
SHEET = ROOT / "scripts" / "worker_sheet" / "sheet.html"
REPAIR = "the workers' sheet quotes this sentence — reword the sheet, rebuild and reprint"


def normalise(text: str) -> str:
    text = html.unescape(text)
    text = re.sub("[’ʼ]", "'", text)
    # "first half " \n "second half" -- one Python literal split over lines.
    text = re.sub(r"(['\"])\s*\n\s*f?(['\"])", "", text)
    return re.sub(r"\s+", " ", text)


def sheet_text() -> str:
    source = SHEET.read_text(encoding="utf-8")
    source = re.sub(r"<style.*?</style>|<!--.*?-->", " ", source, flags=re.S)
    # A value build.mjs fills in («{{PC}}») is what the quote writes «…».
    source = re.sub(r"\{\{[A-Z_]+\}\}", "…", source)
    return normalise(re.sub(r"<[^>]+>", "", source))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    entries = json.loads(QUOTES.read_text(encoding="utf-8"))["quotes"]
    on_sheet = sheet_text()
    sources: dict[str, str] = {}
    problems: list[str] = []
    for entry in entries:
        quote, file = entry["quote"], entry["file"]
        if file not in sources:
            path = ROOT / file
            sources[file] = normalise(path.read_text(encoding="utf-8")) if path.exists() else ""
        parts = entry.get("parts") or [p.strip() for p in normalise(quote).split("…") if p.strip()]
        missing = [p for p in parts if normalise(p) not in sources[file]]
        if missing:
            problems.append(f"«{quote}» no longer stands in {file} — {REPAIR}")
        if f"«{normalise(quote)}»" not in on_sheet:
            problems.append(
                f"«{quote}» is listed but not on {SHEET.relative_to(ROOT).as_posix()} — {REPAIR}"
            )
    for line in problems:
        print(f"FAIL {line}")
    if problems:
        print(f"\n{len(problems)} problem(s) in {len(entries)} quoted sentences.")
        return 1
    print(f"OK {len(entries)} quoted sentences stand in their files and on the sheet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
