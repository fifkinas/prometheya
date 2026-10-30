"""«Нововведення»: the list of what changed on the site, and the site's version («Ю»).

The owner, 17.10.2026: a version written the familiar way (`1.02.07`), a tab
where the director sees every change with its date, weekday, exact time and
author, and an Excel for a period. Before «Ю» the list was a typed module in
the frontend bundle (`Frontend/src/data/changes.ts`, «Р-24»); it moved here so
there is one source for the tab, the dots on the panel's sections and the
workbook, and so the dots are computed beside the `seen_at` they compare with.

**The file.** `Backend/data/changes.json`, one object per entry, newest LAST
(new entries are appended): `at` the exact time the sentence was written, with
its offset (Kyiv); `kind` one of `KINDS`; `section` one of `SECTIONS`; `text`
ONE short Ukrainian sentence of at most `MAX_TEXT` characters saying what
changed and where, in the words of the person it changed things for; `details`
(optional) one to `MAX_DETAIL_LINES` plain lines -- the before, the how, where
to click -- that the tab folds out under the sentence («Ю-8»); `by` the
signature. The rule that keeps it
complete: **an entry lands in the same commit as the change it describes**, so
it reaches the plant with the build that carries it, and never dated ahead of
the clock (a person's «Прочитано» stores the newest entry shown; one dated in
the future would stay hidden from them until its date). `tests/test_changes.py`
checks the shape, the vocabulary, the order and the clock.

**The version.** `1.MM.NN`: the deploy job computes it from `VERSION.json` at
the repo root and the run number (`scripts/release_version.sh`) and bakes it
into the image as `APP_VERSION` / `APP_BUILT_AT` build arguments -- never
through `Backend/.env`, where one changed value recreates Postgres. A local
build has neither and says `dev`.

**The release line.** At boot, once per version, «Система» writes
«Сайт оновлено до версії …» into the admin journal (`record_release`) -- the
release history for all time, in the one place that already keeps everything.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.role_registry import PANEL_SECTIONS
from core.timeutils import to_kyiv
from database.models import AdminActionLog

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "changes.json"

# What a change is, as the chip on the tab and the «Тип» column say it.
KINDS: dict[str, str] = {
    "new": "Нове",
    "fixed": "Виправлено",
    "changed": "Змінено",
    "removed": "Прибрано",
}

# The places a change can be about that are not a section of the control
# panel. An entry about one of them draws no «нове» dot anywhere: the station,
# the cabinet and the tablets have no news surface.
OUTSIDE_AREAS: dict[str, str] = {
    "station": "Екран стола",
    "cabinet": "Кабінет працівника",
    "phone": "Телефон",
    "tablet": "Планшет бригадира",
    "bot": "Telegram-бот",
    "site": "Увесь сайт",
}

# The one vocabulary of `section`: the panel's own section ids (the copy of
# `nav.ts` that `test_panel_sections_edit.py` keeps honest) and the areas
# outside it. The frontend reads it from the payload and never retypes it.
SECTIONS: dict[str, str] = {**PANEL_SECTIONS, **OUTSIDE_AREAS}

# The owner, 30.10.2026 («Ю-8»): the list read as a wall of text. Every entry,
# the history included, is one short sentence; whatever a person needs beyond
# it goes to `details`, which the tab folds out on a click. The history was
# rewritten into this shape with every fact kept -- nothing was cut.
MAX_TEXT = 120
MAX_DETAILS = 600
MAX_DETAIL_LINES = 4
# Words that open a line without saying anything: the sentence and each line
# of the details start with the fact itself.
OPENERS = ("Тепер", "Відтепер", "У цьому оновленні", "Зверніть увагу", "Ми ")
# A full stop, «!» or «?» followed by a capital means a second sentence.
_SECOND_SENTENCE = re.compile(r"[.!?…]\s+[A-ZА-ЯІЇЄҐ«]")
DEV_VERSION = "dev"

RELEASE_ACTOR = "Система"
# A Ukrainian word, as every other type in the admin journal: «Журнал» prints
# the type to the director as it is stored.
RELEASE_ACTION = "Випуск"
RELEASE_WORDS = "Сайт оновлено до версії {version}"


@dataclass(frozen=True)
class Entry:
    at: datetime
    kind: str
    section: str
    text: str
    by: str
    details: str | None = None

    def as_payload(self) -> dict[str, str | None]:
        return {
            "at": self.at.isoformat(),
            "kind": self.kind,
            "section": self.section,
            "text": self.text,
            "details": self.details,
            "by": self.by,
        }

    @property
    def detail_lines(self) -> list[str]:
        return self.details.split("\n") if self.details else []


def _opens_with_filler(line: str) -> bool:
    return line.startswith(OPENERS)


def sentence_problem(text: str) -> str | None:
    """Why `text` is not one short sentence, or None when it is."""
    if len(text) > MAX_TEXT:
        return f"text longer than {MAX_TEXT}"
    if "\n" in text or _SECOND_SENTENCE.search(text):
        return "text is more than one sentence"
    if _opens_with_filler(text):
        return "text starts with an opener"
    return None


def details_problem(details: str, text: str) -> str | None:
    """Why `details` breaks the fold-out's rules, or None when it keeps them."""
    if len(details) > MAX_DETAILS:
        return f"details longer than {MAX_DETAILS}"
    lines = details.split("\n")
    if len(lines) > MAX_DETAIL_LINES:
        return f"details has more than {MAX_DETAIL_LINES} lines"
    for line in lines:
        if not line.strip() or line != line.strip():
            return "details has an empty or padded line"
        if _opens_with_filler(line):
            return "details line starts with an opener"
        if line == text:
            return "details line repeats the text"
    return None


REQUIRED = {"at", "kind", "section", "text", "by"}


class ChangesFileError(ValueError):
    """The file breaks a rule; the message names the entry (developers only)."""


def parse(raw: Any) -> tuple[Entry, ...]:
    """Every entry of the file, checked; newest last, as the file keeps them."""
    if not isinstance(raw, list):
        raise ChangesFileError("changes.json must be a list of entries")
    out: list[Entry] = []
    for index, item in enumerate(raw):
        where = f"entry {index}"
        if not isinstance(item, dict) or set(item) - {"details"} != REQUIRED:
            raise ChangesFileError(f"{where}: exactly at, kind, section, text, by (+ details)")
        if not all(isinstance(item[key], str) and item[key].strip() for key in item):
            raise ChangesFileError(f"{where}: every field is a non-empty string")
        try:
            at = datetime.fromisoformat(item["at"])
        except ValueError as exc:
            raise ChangesFileError(f"{where}: `at` is not an ISO time") from exc
        if at.tzinfo is None:
            raise ChangesFileError(f"{where}: `at` has no offset")
        if item["kind"] not in KINDS:
            raise ChangesFileError(f"{where}: unknown kind {item['kind']!r}")
        if item["section"] not in SECTIONS:
            raise ChangesFileError(f"{where}: unknown section {item['section']!r}")
        problem = sentence_problem(item["text"])
        details = item.get("details")
        if problem is None and details is not None:
            problem = details_problem(details, item["text"])
        if problem:
            raise ChangesFileError(f"{where}: {problem}")
        if out and at < out[-1].at:
            raise ChangesFileError(f"{where}: older than the entry before it (newest last)")
        out.append(Entry(at, item["kind"], item["section"], item["text"], item["by"], details))
    return tuple(out)


_cache: tuple[Entry, ...] | None = None


def entries() -> tuple[Entry, ...]:
    """The file, read once per process: it ships in the image and never changes there."""
    global _cache
    if _cache is None:
        _cache = parse(json.loads(DATA_FILE.read_text(encoding="utf-8")))
    return _cache


def reload() -> None:
    """Forget the cached file (tests)."""
    global _cache
    _cache = None


def newest_first(items: tuple[Entry, ...] | list[Entry]) -> list[Entry]:
    """Newest first; entries of one minute keep the order the file gives them."""
    return [
        entry for _, entry in sorted(enumerate(items), key=lambda p: (-p[1].at.timestamp(), p[0]))
    ]


def app_version() -> str:
    """`1.02.07` on a release image, `dev` anywhere else."""
    return os.getenv("APP_VERSION", "").strip() or DEV_VERSION


def built_at() -> datetime | None:
    """When the release image was built (UTC), or None for a local build."""
    raw = os.getenv("APP_BUILT_AT", "").strip()
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def section_list() -> list[dict[str, Any]]:
    """The vocabulary in order, each with its name and whether it is a panel section."""
    return [
        {"id": key, "label": label, "panel": key in PANEL_SECTIONS}
        for key, label in SECTIONS.items()
    ]


def payload(seen_at: datetime | None) -> dict[str, Any]:
    """`GET /changes`: the version, the list newest first, and what this person has read."""
    stamp = built_at()
    return {
        "version": app_version(),
        "built_at": stamp.isoformat() if stamp else None,
        "seen_at": seen_at.isoformat() if seen_at else None,
        "kinds": [{"id": key, "label": label} for key, label in KINDS.items()],
        "sections": section_list(),
        "entries": [entry.as_payload() for entry in newest_first(entries())],
    }


def select_entries(
    start: date | None = None,
    end: date | None = None,
    kind: str | None = None,
    section: str | None = None,
) -> list[Entry]:
    """The entries of a period (Kyiv days, both ends counted), newest first."""
    chosen = [
        entry
        for entry in entries()
        if (start is None or to_kyiv(entry.at).date() >= start)
        and (end is None or to_kyiv(entry.at).date() <= end)
        and (kind is None or entry.kind == kind)
        and (section is None or entry.section == section)
    ]
    return newest_first(chosen)


async def record_release(db: AsyncSession) -> bool:
    """Write the release line once per version; True when it wrote.

    The last release line is read back from the journal itself, so a restart
    of the same image writes nothing and a rollback to the previous image
    writes its version again -- which is what happened. A local build (`dev`)
    writes nothing.
    """
    version = app_version()
    if version == DEV_VERSION:
        return False
    words = RELEASE_WORDS.format(version=version)
    last = await db.scalar(
        select(AdminActionLog.description)
        .where(AdminActionLog.action_type == RELEASE_ACTION)
        .order_by(AdminActionLog.id.desc())
        .limit(1)
    )
    if last == words:
        return False
    db.add(AdminActionLog(admin_name=RELEASE_ACTOR, action_type=RELEASE_ACTION, description=words))
    await db.commit()
    return True
