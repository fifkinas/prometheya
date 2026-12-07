#!/usr/bin/env python3
"""«Допомога за столом» must not go stale or grow silently («ПГ-5b», plan P-174 D3).

One file, Frontend/src/features/guide/guide.uk.json, is the guide on the
station's drawer, on /help and on the paper. It quotes the screen word for
word, so this check fails, and names the repair, when:

- a sentence a card says the screen shows (`sees`) or a screen word a card
  quotes in «…» no longer stands in the file named beside it;
- a «…» in a card's text is neither part of one of its `sees` nor listed in
  its `quotes`;
- a card breaks the budget the owner's complaint set (28.11.2026: far too
  much text, far too few pictures): a title over six words, a step line over
  nine, more than one «якщо» line on a step, a trouble with more than three
  actions or an action over twelve words;
- a link (`next`), a «Що робити?» pair in the code (`guideCard('…')` under
  Frontend/src) or a picture file does not resolve, or a numbered mark has no
  action of that number (a step names no number, so its picture has none);
- a card carries an address, a phone number, a person's name or a run of
  digits that could be a password.

No dependency; run from the repo root, beside check_comment_language.py:

    python scripts/check_worker_guide.py

Text is compared after the same normalisation on both sides: HTML entities
decoded (JSX writes «зв&apos;язку»), the apostrophes «'» «’» «ʼ» made one,
Python's implicit string concatenation across lines joined, whitespace runs
collapsed. «…» in a sentence is what the screen fills in: each piece around it
must stand in the file on its own (or the entry's explicit `parts`).
"""

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE_DIR = ROOT / "Frontend" / "src" / "features" / "guide"
GUIDE = GUIDE_DIR / "guide.uk.json"
PICTURES = GUIDE_DIR / "pictures"
CODE = ROOT / "Frontend" / "src"
REPAIR = "the guide quotes this sentence — reword the card in guide.uk.json (the paper is reprinted)"
OUTLINES = {"pc", "scanner"}

TITLE_WORDS = 6
STEP_WORDS = 9
ACTIONS = 3
ACTION_WORDS = 12

# What a card may never carry (D3): an address, a phone number, a name, a password.
FORBIDDEN = [
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "an IP address"),
    (re.compile(r"https?://|www\.|@"), "an address"),
    (re.compile(r"\+?\d[\d ()-]{7,}\d"), "a phone number"),
    (re.compile(r"\d{4,}"), "a run of digits (a password or a number)"),
    # «Шевченко Н. М.»: a surname with initials is a person.
    (re.compile(r"[А-ЯІЇЄҐ][а-яіїєґ'’]+ [А-ЯІЇЄҐ]\.\s?[А-ЯІЇЄҐ]\."), "a person's name"),
]
PAIR = re.compile(r"guideCard\(\s*['\"]([a-z0-9-]+)['\"]\s*\)")
QUOTED = re.compile(r"«([^«»]*(?:«[^«»]*»[^«»]*)*)»")


def normalise(text: str) -> str:
    text = html.unescape(text)
    text = re.sub("[’ʼ]", "'", text)
    # "first half " \n "second half" -- one Python literal split over lines.
    text = re.sub(r"(['\"])\s*\n\s*f?(['\"])", "", text)
    return re.sub(r"\s+", " ", text)


def words(text: str) -> int:
    """Words a reader reads: a dash or an arrow standing alone is not one."""
    return len([w for w in text.split() if re.search(r"\w", w)])


class Checker:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.sources: dict[str, str] = {}
        self.sentences = 0

    def fail(self, line: str) -> None:
        self.problems.append(line)

    def stands(self, where: str, entry: dict) -> None:
        """One quoted sentence still stands in the file named beside it."""
        text, file = entry["text"], entry["file"]
        if file not in self.sources:
            path = ROOT / file
            self.sources[file] = normalise(path.read_text(encoding="utf-8")) if path.exists() else ""
            if not path.exists():
                self.fail(f"{where}: {file} does not exist")
        parts = entry.get("parts") or [p.strip() for p in normalise(text).split("…") if p.strip()]
        if any(normalise(p) not in self.sources[file] for p in parts):
            self.fail(f"{where}: «{text}» no longer stands in {file} — {REPAIR}")
        self.sentences += 1

    def quotes_of(self, where: str, texts: list[str], sees: list[dict], quotes: list[dict]) -> None:
        """Every «…» in a card's own words is a screen word with its file."""
        listed = {normalise(q["text"]) for q in quotes}
        seen = [normalise(s["text"]) for s in sees]
        for text in texts:
            for quoted in QUOTED.findall(text):
                q = normalise(quoted)
                if q in listed or any(q in s for s in seen):
                    continue
                self.fail(f"{where}: «{quoted}» is quoted but neither in `sees` nor in `quotes`")
        for entry in quotes:
            self.stands(where, entry)
            if not any(normalise(entry["text"]) in normalise(t) for t in texts):
                self.fail(f"{where}: `quotes` lists «{entry['text']}», which no text of the card quotes")

    def forbidden(self, where: str, texts: list[str], check_code: str) -> None:
        for text in texts:
            bare = text.replace(check_code, "")
            for pattern, what in FORBIDDEN:
                if pattern.search(bare):
                    self.fail(f"{where}: carries {what}: «{text}»")

    def picture(self, where: str, card: dict, actions: int) -> None:
        picture = card.get("picture")
        if not picture:
            return
        kind = picture.get("kind")
        if kind in ("photo", "screen"):
            file = picture.get("file", "")
            if not (PICTURES / file).is_file():
                self.fail(f"{where}: picture {file} is not in {PICTURES.relative_to(ROOT).as_posix()}")
        elif kind == "outline":
            if picture.get("outline") not in OUTLINES:
                self.fail(f"{where}: unknown outline {picture.get('outline')!r}")
        else:
            self.fail(f"{where}: unknown picture kind {kind!r}")
        if not picture.get("alt"):
            self.fail(f"{where}: the picture has no alt text")
        numbers = [m["n"] for m in picture.get("marks", [])]
        if "lens" in picture:
            numbers.append(picture["lens"]["n"])
        if card["kind"] == "step" and numbers:
            self.fail(f"{where}: a step names no number, so its picture carries no numbered mark")
        for n in numbers:
            if not 1 <= n <= actions:
                self.fail(f"{where}: mark {n} has no action of that number")

    def card(self, card: dict, ids: set[str], groups: set[str], check_code: str) -> None:
        where = f"card {card.get('id', '?')}"
        kind = card.get("kind")
        if kind not in ("step", "trouble"):
            self.fail(f"{where}: kind must be step or trouble")
            return
        if card.get("group") not in groups:
            self.fail(f"{where}: unknown group {card.get('group')!r}")
        if (kind == "step") != (card.get("group") == "start"):
            self.fail(f"{where}: steps live in the group «start», troubles outside it")
        title = card.get("title", "")
        if not title or words(title) > TITLE_WORDS:
            self.fail(f"{where}: the title has {words(title)} words; at most {TITLE_WORDS}")
        actions = card.get("do", [])
        if kind == "step":
            line = card.get("line", "")
            if not line or words(line) > STEP_WORDS:
                self.fail(f"{where}: the step line has {words(line)} words; at most {STEP_WORDS}")
            if actions:
                self.fail(f"{where}: a step is one line, not a list of actions")
            ifs = card.get("if", [])
            if len(ifs) > 1:
                self.fail(f"{where}: a step has at most one «якщо» line")
            texts = [title, line, *ifs]
        else:
            if not 1 <= len(actions) <= ACTIONS:
                self.fail(f"{where}: {len(actions)} actions; between 1 and {ACTIONS}")
            for action in actions:
                if words(action) > ACTION_WORDS:
                    self.fail(f"{where}: «{action}» has {words(action)} words; at most {ACTION_WORDS}")
            texts = [title, *actions] + ([card["first"]] if card.get("first") else [])
        sees = card.get("sees", [])
        for entry in sees:
            self.stands(where, entry)
        if sees and card.get("look") not in ("strip", "warn", "red", "plain"):
            self.fail(f"{where}: a card with `sees` names how the screen draws them (`look`)")
        self.quotes_of(where, texts, sees, card.get("quotes", []))
        for target in card.get("next", []):
            if target not in ids:
                self.fail(f"{where}: `next` names {target!r}, which is no card")
        if card.get("needs") not in (None, "pc", "printer"):
            self.fail(f"{where}: `needs` is pc, printer or absent")
        self.forbidden(where, texts + [s["text"] for s in sees] + card.get("asks", []), check_code)
        self.picture(where, card, len(actions))

    def pairs(self, ids: set[str]) -> int:
        """Every «Що робити?» in the code names a card that exists."""
        count = 0
        for path in CODE.rglob("*.ts*"):
            if ".test." in path.name:
                continue
            for target in PAIR.findall(path.read_text(encoding="utf-8")):
                count += 1
                if target not in ids:
                    rel = path.relative_to(ROOT).as_posix()
                    self.fail(f"{rel}: guideCard('{target}') names no card of the guide")
        return count


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    guide = json.loads(GUIDE.read_text(encoding="utf-8"))
    check = Checker()
    cards = guide["cards"]
    ids = [c["id"] for c in cards]
    for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
        check.fail(f"card {duplicate}: the id is used twice")
    groups = {g["id"] for g in guide["groups"]}
    for card in cards:
        check.card(card, set(ids), groups, guide["checkCode"])
    for name in ("afterShift", "home"):
        block = guide[name]
        check.quotes_of(name, [block["text"]], [], block.get("quotes", []))
        check.forbidden(name, [block["text"]], guide["checkCode"])
    pairs = check.pairs(set(ids))
    for line in check.problems:
        print(f"FAIL {line}")
    if check.problems:
        print(f"\n{len(check.problems)} problem(s) in {len(cards)} cards.")
        return 1
    print(
        f"OK {len(cards)} cards, {check.sentences} quoted screen sentences, "
        f"{pairs} «Що робити?» pairs in the code."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
