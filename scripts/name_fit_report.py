"""Which battery cards' names may not fit on which printer («НЛ-3b») -- read-only.

    docker compose cp scripts/name_fit_report.py backend:/app/
    docker compose exec -T -w /app backend python name_fit_report.py

The same answer as «Назви, що не влазять: N» on «Принтери та формати»
(`printer_admin_service.name_fit_by_printer`): per printer, the active cards
whose article the estimate says may run past the edge on «Шрифт принтера», or
the engine refuses. Card names only -- articles, never people. Nothing is
written; exit 0 always.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path


def _backend_dir() -> Path:
    """Backend/ in a checkout, /app in the image -- the check_backup_restore.py rule."""
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "services" / "printer_admin_service.py").is_file():
            return candidate
    sys.exit("Backend/ not found -- run this from the repo root or the backend container")


async def run() -> int:
    from core.printer_registry import refresh_printers
    from database.config import AsyncSessionLocal
    from services.printer_admin_service import name_fit_by_printer

    async with AsyncSessionLocal() as db:
        await refresh_printers(db)
        found = await name_fit_by_printer(db)
    for code in sorted(found):
        names = found[code]
        print(f"[НЛ-3b] {code}: {len(names)}")
        for entry in names:
            print(f"  #{entry['id']} {entry['name']}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(_backend_dir()))
    sys.exit(asyncio.run(run()))
