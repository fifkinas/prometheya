"""Closes the self-marked shifts «ДФ-1» left as drafts — dry run by default.

    docker compose cp scripts/repair_self_marked_drafts.py backend:/app/
    docker compose exec -T -w /app backend python repair_self_marked_drafts.py --shift 2110 --shift 1563
    docker compose exec -T -w /app backend python repair_self_marked_drafts.py --shift 2110 --shift 1563 --apply

Without `--apply` it reads every named shift and prints what it would do;
with it, each shift is repaired in its own transaction and re-read under a
row lock first, so a foreman who submits between the two runs makes it refuse
rather than undo his submit. What a repair is, what it refuses and what the
plant sees afterwards (a «Корекція» file per past date) is in
`Backend/services/self_mark_repair.py`.

Run it only after fix A (`50eba49`) is deployed: before it, one look at
«Панель бригадира» turns the repaired shift back into a draft. An image without
the fix has no `services.self_mark_repair`, and this script stops at the import.

Exit 0 when every shift is repairable (or repaired), 1 when any one refused.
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


sys.path.insert(0, str(_backend_dir()))


async def _run(shift_ids: list[int], apply: bool) -> int:
    try:
        from services.self_mark_repair import apply_repair, plan_repair, report_line
    except ImportError:
        print(
            "[РЕМОНТ ДФ-1] у цьому образі немає виправлення ДФ-1 (50eba49) — "
            "спершу розгорніть його, інакше перший же погляд у панель бригадира зламає зміну знову."
        )
        return 1
    from database.config import AsyncSessionLocal

    refused = 0
    for shift_id in shift_ids:
        async with AsyncSessionLocal() as db:
            report = await (apply_repair(db, shift_id) if apply else plan_repair(db, shift_id))
        print(report_line(report))
        if report.refusal is not None:
            refused += 1
    if not apply:
        print("[РЕМОНТ ДФ-1] це перегляд — нічого не записано. Щоб виконати: додайте --apply.")
    return 1 if refused else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--shift", type=int, action="append", required=True, help="shift id; repeat for several"
    )
    parser.add_argument("--apply", action="store_true", help="write; without it the run only reads")
    args = parser.parse_args()
    # The same shift twice would be refused the second time («уже не чернетка»)
    # and read as a failure; the order the owner typed is kept.
    shift_ids = list(dict.fromkeys(args.shift))
    sys.exit(asyncio.run(_run(shift_ids, args.apply)))


if __name__ == "__main__":
    main()
