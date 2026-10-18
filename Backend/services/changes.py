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
one Ukrainian sentence of at most `MAX_TEXT` characters, in the words of the
person it changed things for; `by` the signature. The rule that keeps it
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

MAX_TEXT = 400
# The list kept before «Ю» («Р-24») had no limit, and six of its sentences run
# 401-532 characters. They are history and stay word for word under this
# looser cap; every entry from «Ю» on keeps to `MAX_TEXT`.
HISTORY_MAX_TEXT = 600
STRICT_FROM = datetime.fromisoformat("2026-10-18T00:00:00+03:00")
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

    def as_payload(self) -> dict[str, str]:
        return {
            "at": self.at.isoformat(),
            "kind": self.kind,
            "section": self.section,
            "text": self.text,
            "by": self.by,
        }


def text_limit(at: datetime) -> int:
    """The longest sentence an entry written at `at` may carry."""
    return MAX_TEXT if at >= STRICT_FROM else HISTORY_MAX_TEXT


class ChangesFileError(ValueError):
    """The file breaks a rule; the message names the entry (developers only)."""


def parse(raw: Any) -> tuple[Entry, ...]:
    """Every entry of the file, checked; newest last, as the file keeps them."""
    if not isinstance(raw, list):
        raise ChangesFileError("changes.json must be a list of entries")
    out: list[Entry] = []
    for index, item in enumerate(raw):
        where = f"entry {index}"
        if not isinstance(item, dict) or set(item) != {"at", "kind", "section", "text", "by"}:
            raise ChangesFileError(f"{where}: exactly at, kind, section, text, by")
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
        limit = text_limit(at)
        if len(item["text"]) > limit:
            raise ChangesFileError(f"{where}: text longer than {limit}")
        if out and at < out[-1].at:
            raise ChangesFileError(f"{where}: older than the entry before it (newest last)")
        out.append(Entry(at, item["kind"], item["section"], item["text"], item["by"]))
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
