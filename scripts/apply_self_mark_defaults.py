"""Turns «Може відмічати себе» on for the seniors and the group leader — dry run by default.

    docker compose cp scripts/apply_self_mark_defaults.py backend:/app/
    docker compose exec -T -w /app backend python apply_self_mark_defaults.py
    docker compose exec -T -w /app backend python apply_self_mark_defaults.py --apply

«Ч-1» (16.10.2026) makes the switch follow the post: a card created on, or
moved onto, «Старший паяльщик», «Старший зварник» or «Груп лідер» starts with
it on. Cards that reached those posts before the deploy kept false. This
script finds exactly them — live rows on the three posts with the switch off —
and nothing else: another post's true (the live shift lead and HR, Х-M's
backfill) is never read, let alone cleared. The rule and the queries are in
`Backend/services/self_attendance.py` (`cards_below_post_default`,
`apply_post_defaults`).

Without `--apply` it prints the rows that would flip, names masked as
`<ПІБ>` — the output is pasted into the chat, and a name there is a person's
data in a place it does not belong. With `--apply` it flips them in one
transaction and writes one journal line per person. On the plant on
16.10.2026 every live senior and the group leader already held true, so the
expected answer today is «0».

Exit 0 always: there is nothing here that can refuse.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path


def _backend_dir() -> Path:
    """Backend/ in a checkout, /app in the image — the check_backup_restore.py rule."""
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "services" / "scheduler_service.py").is_file():
            return candidate
    sys.exit("Backend/ not found -- run this from the repo root or the backend container")


def report_line(worker_id: int, unique_code: str, post_code: str | None) -> str:
    """One card, without the name: the id and the number find it, the name is not needed."""
    return f"  #{worker_id} <ПІБ> (табельний {unique_code}, посада {post_code}): Ні → Так"


async def run(apply: bool) -> int:
    from database.config import AsyncSessionLocal
    from services.self_attendance import apply_post_defaults, cards_below_post_default

    async with AsyncSessionLocal() as db:
        cards = await (apply_post_defaults(db) if apply else cards_below_post_default(db))
        lines = [report_line(w.id, w.unique_code, w.specialization) for w in cards]
    verb = "увімкнено" if apply else "буде увімкнено"
    print(f"[Ч-1] «Може відмічати себе» {verb}: {len(lines)}")
    for line in lines:
        print(line)
    if not apply:
        print("[Ч-1] це перегляд — нічого не записано. Щоб виконати: додайте --apply.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--apply", action="store_true", help="write; without it the run only reads")
    args = parser.parse_args()
    sys.path.insert(0, str(_backend_dir()))
    sys.exit(asyncio.run(run(args.apply)))


if __name__ == "__main__":
    main()
