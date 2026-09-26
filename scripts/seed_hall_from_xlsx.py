"""Converts the owner's hall workbook into the hall plan's first drawing («О-5»).

The owner kept the shop floor in «СХЕМА ЗАЛУ НАРЯД.xlsx». Its two «(2)» sheets
are the v2 plan: soldering and welding benches with their feeders and racks
and the holder assembly seats on one sheet, balancer and strip preparation,
the tunnels, racks and packing on the other. There is no metre anywhere in the
workbook, so a cell becomes one step of the constructor's 40 px grid and the
second sheet is laid to the right of the first; the owner moves things to
where they really stand on the plan itself.

    python scripts/seed_hall_from_xlsx.py --xlsx "C:/Users/<you>/Downloads/СХЕМА ЗАЛУ НАРЯД.xlsx"

writes `Backend/services/hall_layout.json`, which is committed: the plant seeds
from that file (`POST /api/v1/production/hall/seed`, «Заповнити з книги залу»
on an empty plan), never from the workbook, so the workbook -- which carries
people's names on its first sheet -- stays on the owner's machine.

What becomes what (the codes follow «О-3»: «буква ділянки + ряд_місце»):

  * `r_p` cells of the soldering block -> `s{r}_{p}`, «Пайка r_p»; of the
    welding block -> `w{r}_{p}`, «Зварка r_p». These are the 56 benches that
    `mint`: the seed gives them `workplaces` rows, switched off.
  * «фідер_П_n» / «фідер_Св_n» -> feeders; «СТЕЛАЖ_n» / «Стелаж» -> racks.
  * the «П.І.Б.» seats under the welding block (the holder assembly) ->
    `a{r}_{p}`; «PREP_n» under «Балансир» -> `b1_{n}`, under «Стрічка» ->
    `l1_{n}`; «ТУНЕЛЬ_n» -> `u{n}`; «П_r_p» -> `p{r}_{p}`. All of these stay
    on paper (`planned_code`) until somebody presses «Створити стіл».
  * a zone around each block, carrying the letter a new table there is coded by.

Run from the repo root. The output is deterministic: the same workbook gives
the same file byte for byte.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "Backend" / "services" / "hall_layout.json"
DEFAULT_XLSX = Path.home() / "Downloads" / "СХЕМА ЗАЛУ НАРЯД.xlsx"

CELL = 40
PAD = 20
FLOOR_SHEET = "холдер_сварка_пайка (2)"
PREP_SHEET = "упаковка_препарація_тунель (2)"
# The second sheet starts two cells to the right of the first one's last column.
PREP_OFFSET_COLS = 19

# The soldering block ends above row 20, the welding block above row 40, and
# the holder assembly seats are below it.
SOLDER_LAST_ROW = 20
WELD_LAST_ROW = 40

BENCH = re.compile(r"(\d)_(\d)")
FEEDER_SOLDER = re.compile(r"фідер_П_?(\d)")
FEEDER_WELD = re.compile(r"фідер_Св_?(\d)", re.IGNORECASE)
RACK_NUMBERED = re.compile(r"СТЕЛАЖ_(\d)")
PREP = re.compile(r"PREP_(\d)")
TUNNEL = re.compile(r"ТУНЕЛЬ_(\d)")
PACKING = re.compile(r"П_(\d)_(\d)")


class Sheet:
    """One worksheet's cells with each merged range's size, in grid pixels."""

    def __init__(self, ws: Any, offset_cols: int = 0) -> None:
        self.offset = offset_cols
        spans: dict[tuple[int, int], tuple[int, int]] = {}
        for rng in ws.merged_cells.ranges:
            spans[(rng.min_row, rng.min_col)] = (
                rng.max_col - rng.min_col + 1,
                rng.max_row - rng.min_row + 1,
            )
        self.cells: list[tuple[int, int, str, int, int]] = []
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None:
                    continue
                text = str(cell.value).strip()
                if not text:
                    continue
                cols, rows = spans.get((cell.row, cell.column), (1, 1))
                self.cells.append((cell.row, cell.column, text, cols, rows))
        self.cells.sort()

    def box(self, row: int, col: int, cols: int = 1, rows: int = 1) -> dict[str, int]:
        return {
            "x": (col - 1 + self.offset) * CELL,
            "y": (row - 1) * CELL,
            "w": cols * CELL,
            "h": rows * CELL,
        }


def _item(
    item_id: str, kind: str, box: dict[str, int], z: int, payload: dict[str, Any]
) -> dict[str, Any]:
    return {"id": item_id, "kind": kind, **box, "z": z, "payload": payload}


def _table(
    code: str, label: str, box: dict[str, int], station_kind: str | None, *, mint: bool
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "planned_code": code,
        "label_uk": label,
        "station_kind": station_kind,
    }
    if mint:
        payload["mint"] = True
    return _item(f"wp-{code}", "workplace", box, 2, payload)


def _zone(zone_id: str, label: str, letter: str, members: list[dict[str, Any]]) -> dict[str, Any]:
    left = min(m["x"] for m in members) - PAD
    top = min(m["y"] for m in members) - PAD
    right = max(m["x"] + m["w"] for m in members) + PAD
    bottom = max(m["y"] + m["h"] for m in members) + PAD
    box = {"x": left, "y": top, "w": right - left, "h": bottom - top}
    return _item(zone_id, "zone", box, 0, {"label": label, "letter": letter})


def floor_sheet(sheet: Sheet) -> list[dict[str, Any]]:
    solder: list[dict[str, Any]] = []
    weld: list[dict[str, Any]] = []
    seats: list[tuple[int, int, int, int]] = []
    for row, col, text, cols, rows in sheet.cells:
        box = sheet.box(row, col, cols, rows)
        bench = BENCH.fullmatch(text)
        if bench and row < SOLDER_LAST_ROW:
            r, p = bench.groups()
            solder.append(_table(f"s{r}_{p}", f"Пайка {r}_{p}", box, "soldering", mint=True))
        elif bench and row < WELD_LAST_ROW:
            r, p = bench.groups()
            weld.append(_table(f"w{r}_{p}", f"Зварка {r}_{p}", box, "welding", mint=True))
        elif match := FEEDER_SOLDER.fullmatch(text):
            n = match.group(1)
            solder.append(_item(f"feeder-fs{n}", "feeder", box, 1, {"label": f"Фідер пайки {n}"}))
        elif match := FEEDER_WELD.fullmatch(text):
            n = match.group(1)
            weld.append(_item(f"feeder-fw{n}", "feeder", box, 1, {"label": f"Фідер зварки {n}"}))
        elif match := RACK_NUMBERED.fullmatch(text):
            n = match.group(1)
            if row < SOLDER_LAST_ROW:
                solder.append(
                    _item(f"rack-s{n}", "rack", box, 1, {"label": f"Стелаж пайки {n}"})
                )
            else:
                weld.append(_item(f"rack-w{n}", "rack", box, 1, {"label": f"Стелаж зварки {n}"}))
        elif text == "П.І.Б." and row >= WELD_LAST_ROW:
            seats.append((row, col, cols, rows))

    # The holder seats: rows top to bottom, places left to right.
    assembly: list[dict[str, Any]] = []
    seat_rows = sorted({row for row, _, _, _ in seats})
    for r, seat_row in enumerate(seat_rows, start=1):
        in_row = sorted((col, cols, rows) for row, col, cols, rows in seats if row == seat_row)
        for p, (col, cols, rows) in enumerate(in_row, start=1):
            box = sheet.box(seat_row, col, cols, rows)
            assembly.append(_table(f"a{r}_{p}", f"Збирання {r}_{p}", box, "assembly", mint=False))

    return [
        _zone("zone-s", "Пайка", "s", solder),
        *solder,
        _zone("zone-w", "Зварка", "w", weld),
        *weld,
        _zone("zone-a", "Збирання (холдери)", "a", assembly),
        *assembly,
    ]


def prep_sheet(sheet: Sheet) -> list[dict[str, Any]]:
    balancer: list[dict[str, Any]] = []
    strip: list[dict[str, Any]] = []
    tunnels: list[dict[str, Any]] = []
    packing: list[dict[str, Any]] = []
    racks: list[dict[str, Any]] = []
    header: str | None = None
    for row, col, text, cols, rows in sheet.cells:
        box = sheet.box(row, col, cols, rows)
        if text in ("Балансир", "Стрічка"):
            header = text
        elif match := PREP.fullmatch(text):
            n = match.group(1)
            if header == "Балансир":
                balancer.append(_table(f"b1_{n}", f"Балансир {n}", box, None, mint=False))
            elif header == "Стрічка":
                strip.append(_table(f"l1_{n}", f"Стрічка {n}", box, None, mint=False))
        elif match := TUNNEL.fullmatch(text):
            n = match.group(1)
            tunnels.append(_table(f"u{n}", f"Тунель {n}", box, None, mint=False))
        elif match := PACKING.fullmatch(text):
            r, p = match.groups()
            packing.append(_table(f"p{r}_{p}", f"Упаковка {r}_{p}", box, None, mint=False))
        elif text == "Стелаж":
            n = len(racks) + 1
            racks.append(_item(f"rack-{n}", "rack", box, 1, {"label": f"Стелаж {n}"}))

    return [
        _zone("zone-b", "Балансир", "b", balancer),
        *balancer,
        _zone("zone-l", "Стрічка", "l", strip),
        *strip,
        _zone("zone-u", "Тунель", "u", tunnels),
        *tunnels,
        *racks,
        _zone("zone-p", "Упаковка", "p", packing),
        *packing,
    ]


def build(xlsx: Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx)
    for name in (FLOOR_SHEET, PREP_SHEET):
        if name not in wb.sheetnames:
            sys.exit(f"The workbook has no sheet «{name}» -- is this the hall workbook?")
    items = floor_sheet(Sheet(wb[FLOOR_SHEET])) + prep_sheet(
        Sheet(wb[PREP_SHEET], offset_cols=PREP_OFFSET_COLS)
    )
    return {
        "source": xlsx.name,
        "sheets": [FLOOR_SHEET, PREP_SHEET],
        "grid": CELL,
        "items": items,
    }


def render(layout: dict[str, Any]) -> str:
    """One item per line, so a moved bench is a one-line diff in review."""
    head = {key: value for key, value in layout.items() if key != "items"}
    lines = [json.dumps(item, ensure_ascii=False) for item in layout["items"]]
    body = ",\n  ".join(lines)
    opening = json.dumps(head, ensure_ascii=False)[:-1]
    return f'{opening}, "items": [\n  {body}\n]}}\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if not args.xlsx.is_file():
        sys.exit(f"{args.xlsx} not found -- pass --xlsx with the hall workbook")

    layout = build(args.xlsx)
    items = layout["items"]
    tables = [i for i in items if i["kind"] == "workplace"]
    minted = [t for t in tables if t["payload"].get("mint")]
    by_kind: dict[str, int] = {}
    for item in items:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1

    args.out.write_text(render(layout), encoding="utf-8", newline="\n")
    print(f"{args.out.relative_to(ROOT)}: {len(items)} items")
    print("  by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(by_kind.items())))
    print(f"  tables: {len(tables)}, of which get a row on seeding: {len(minted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
