"""Converts the owner's hall workbook into the hall plan's first drawing («О-5», «Я-5b»).

The owner keeps the shop floor in «СХЕМА ЗАЛУ НАРЯД.xlsx». Its two «(2)»
sheets are the v2 plan: soldering and welding benches with their feeders and
racks and the holder assembly seats on one sheet, balancer and strip
preparation, the tunnels, racks and packing on the other. There is no metre
anywhere in the workbook, so a row becomes one step of the constructor's
40 px grid («1 клітинка = 0,5 м» on the screen), a column one step too -- two
for the columns that hold the tables, so a table is 2 × 1 cells as it is on
the floor. Each sheet is one room, the second to the right of the first with
a corridor between; the owner draws doors and windows by hand (the workbook
has none) and moves things to where they really stand.

    python -I scripts/seed_hall_from_xlsx.py --xlsx "C:/Users/<you>/Downloads/СХЕМА ЗАЛУ НАРЯД (1).xlsx"

writes `Backend/services/hall_layout.json`, which is committed: the plant seeds
from that file (`POST /api/v1/production/hall/seed`, «Заповнити з книги залу»),
never from the workbook, so the workbook -- a download that may carry people's
names -- stays on the owner's machine and is only read here, as data. Run it
with `-I` from the repo, never from the folder the workbook is in.

What becomes what (the codes follow «О-3»: «буква ділянки + ряд_місце»):

  * `r_p` cells of the soldering block -> `s{r}_{p}`, «Пайка r_p»; of the
    welding block -> `w{r}_{p}`, «Зварка r_p». These are the 56 benches that
    `mint`: the seed gives them `workplaces` rows, switched off.
  * «фідер_П_n» / «фідер_Св_n» -> feeders; «СТЕЛАЖ_n» / «Стелаж» -> racks.
  * the «П.І.Б.» seats under the welding block (the holder assembly) ->
    `a{r}_{p}`; «PREP_n» under «Балансир» -> `b1_{n}`, under «Стрічка» ->
    `l1_{n}`, each line's header a belt behind its tables; «П_r_p» ->
    `p{r}_{p}`. All of these stay on paper (`planned_code`) until somebody
    presses «Створити стіл».
  * «ТУНЕЛЬ_n» -> a tunnel (`fixture`), its two operator cells -> the stubs
    `u{n}_l` / `u{n}_r` («Тунель n, ліворуч / праворуч»); the «П.І.Б.» cells
    between the racks under the tunnels -> `u_s{n}` («Стелаж, місце n»).
  * the unnamed bordered boxes of the second sheet -> `fixture` «?», for the
    owner to name.
  * a zone around each block, with the letter a new table there is coded by
    and its tint; a room around each sheet.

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
from openpyxl.utils.cell import range_boundaries

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "Backend" / "services" / "hall_layout.json"
DEFAULT_XLSX = Path.home() / "Downloads" / "СХЕМА ЗАЛУ НАРЯД (1).xlsx"

CELL = 40
# A zone's margin round its members, and a room's round everything in it.
PAD = 20
ROOM_PAD = 40
# The corridor between the two rooms, in cells.
CORRIDOR_CELLS = 6

FLOOR_SHEET = "холдер_сварка_пайка (2)"
PREP_SHEET = "упаковка_препарація_тунель (2)"

# The columns that hold tables are two cells wide; every other column one.
FLOOR_WIDE = {4, 5, 13, 14}  # D, E (4_x | 3_x) and M, N (2_x | 1_x)
PREP_WIDE = {2, 7, 12, 15}  # B, G, L (packing) and O (PREP)

# The soldering block ends above row 20, the welding block above row 40, and
# the holder assembly seats are below it.
SOLDER_LAST_ROW = 20
WELD_LAST_ROW = 40
# On the second sheet the tunnels' operator cells are in this row, and the
# seats between the racks below the tunnels start under it.
TUNNEL_SEAT_ROW = 23
RACK_FIRST_ROW = 31
RACK_LAST_ROW = 38

# Boxes the second sheet draws with a border and no name. The owner names them.
UNNAMED_BOXES = ("E5:F13", "B18:F21", "K18:O21")

ROOM_LABELS = {FLOOR_SHEET: "Холдер, зварка, пайка", PREP_SHEET: "Упаковка, препарація, тунель"}
# The tints of «Я-3», by zone letter.
ZONE_COLORS = {
    "s": "amber",
    "w": "sky",
    "a": "green",
    "b": "sand",
    "l": "lavender",
    "u": "graphite",
    "p": "coral",
}

BENCH = re.compile(r"(\d)_(\d)")
FEEDER_SOLDER = re.compile(r"фідер_П_?(\d)")
FEEDER_WELD = re.compile(r"фідер_Св_?(\d)", re.IGNORECASE)
RACK_NUMBERED = re.compile(r"СТЕЛАЖ_(\d)")
PREP = re.compile(r"PREP_(\d)")
TUNNEL = re.compile(r"ТУНЕЛЬ_(\d)")
PACKING = re.compile(r"П_(\d)_(\d)")
SEAT = "П.І.Б."


class Sheet:
    """One worksheet's cells with each merged range's size, in grid pixels."""

    def __init__(self, ws: Any, wide: set[int]) -> None:
        self.ws = ws
        self.wide = wide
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

    def x(self, col: int) -> int:
        """The left edge of a column: the widths of every column before it."""
        return sum(2 if c in self.wide else 1 for c in range(1, col)) * CELL

    def box(self, row: int, col: int, cols: int = 1, rows: int = 1) -> dict[str, int]:
        left = self.x(col)
        return {"x": left, "y": (row - 1) * CELL, "w": self.x(col + cols) - left, "h": rows * CELL}

    def table_box(self, row: int, col: int) -> dict[str, int]:
        """A table is two cells by one, from its column's left edge."""
        return {"x": self.x(col), "y": (row - 1) * CELL, "w": 2 * CELL, "h": CELL}

    def bordered(self, ref: str) -> bool:
        """Whether a range's top-left cell has a border: the box is still in the workbook."""
        min_col, min_row, _, _ = range_boundaries(ref)
        border = self.ws.cell(row=min_row, column=min_col).border
        return any(getattr(border, side).style for side in ("left", "right", "top", "bottom"))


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


def _fixture(item_id: str, kind: str, label: str | None, box: dict[str, int]) -> dict[str, Any]:
    # No label for a box the sheet leaves unnamed: the canvas then names it by
    # its kind, rather than drawing a bare "?" (the browser look, 17.10.2026).
    payload: dict[str, Any] = {"kind": kind}
    if label is not None:
        payload["label"] = label
    return _item(item_id, "fixture", box, 1, payload)


def _bounds(members: list[dict[str, Any]], pad: int) -> dict[str, int]:
    left = min(m["x"] for m in members) - pad
    top = min(m["y"] for m in members) - pad
    right = max(m["x"] + m["w"] for m in members) + pad
    bottom = max(m["y"] + m["h"] for m in members) + pad
    return {"x": left, "y": top, "w": right - left, "h": bottom - top}


def _zone(zone_id: str, label: str, letter: str, members: list[dict[str, Any]]) -> dict[str, Any]:
    payload = {"label": label, "letter": letter, "color": ZONE_COLORS[letter]}
    return _item(zone_id, "zone", _bounds(members, PAD), 0, payload)


def floor_sheet(sheet: Sheet) -> list[dict[str, Any]]:
    solder: list[dict[str, Any]] = []
    weld: list[dict[str, Any]] = []
    seats: list[tuple[int, int]] = []
    for row, col, text, cols, rows in sheet.cells:
        box = sheet.box(row, col, cols, rows)
        bench = BENCH.fullmatch(text)
        if bench and row < SOLDER_LAST_ROW:
            r, p = bench.groups()
            solder.append(
                _table(
                    f"s{r}_{p}", f"Пайка {r}_{p}", sheet.table_box(row, col), "soldering", mint=True
                )
            )
        elif bench and row < WELD_LAST_ROW:
            r, p = bench.groups()
            weld.append(
                _table(
                    f"w{r}_{p}", f"Зварка {r}_{p}", sheet.table_box(row, col), "welding", mint=True
                )
            )
        elif match := FEEDER_SOLDER.fullmatch(text):
            n = match.group(1)
            solder.append(_item(f"feeder-fs{n}", "feeder", box, 1, {"label": f"Фідер пайки {n}"}))
        elif match := FEEDER_WELD.fullmatch(text):
            n = match.group(1)
            weld.append(_item(f"feeder-fw{n}", "feeder", box, 1, {"label": f"Фідер зварки {n}"}))
        elif match := RACK_NUMBERED.fullmatch(text):
            n = match.group(1)
            if row < SOLDER_LAST_ROW:
                solder.append(_item(f"rack-s{n}", "rack", box, 1, {"label": f"Стелаж пайки {n}"}))
            else:
                weld.append(_item(f"rack-w{n}", "rack", box, 1, {"label": f"Стелаж зварки {n}"}))
        elif text == SEAT and row >= WELD_LAST_ROW:
            seats.append((row, col))

    # The holder seats: rows top to bottom, places left to right.
    assembly: list[dict[str, Any]] = []
    seat_rows = sorted({row for row, _ in seats})
    for r, seat_row in enumerate(seat_rows, start=1):
        in_row = sorted(col for row, col in seats if row == seat_row)
        for p, col in enumerate(in_row, start=1):
            box = sheet.table_box(seat_row, col)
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
    rack_seats: list[tuple[int, int, int]] = []
    header: str | None = None
    lines: dict[str, list[int]] = {"Балансир": [], "Стрічка": []}
    for row, col, text, cols, rows in sheet.cells:
        box = sheet.box(row, col, cols, rows)
        if text in lines:
            header = text
        elif match := PREP.fullmatch(text):
            n = match.group(1)
            if header is None:
                continue
            lines[header].append(row)
            box = sheet.table_box(row, col)
            if header == "Балансир":
                balancer.append(_table(f"b1_{n}", f"Балансир {n}", box, None, mint=False))
            else:
                strip.append(_table(f"l1_{n}", f"Стрічка {n}", box, None, mint=False))
        elif match := TUNNEL.fullmatch(text):
            n = match.group(1)
            tunnel = _fixture(f"fixture-u{n}", "tunnel", f"Тунель {n}", box)
            seat_y = (TUNNEL_SEAT_ROW - 1) * CELL
            left = {"x": tunnel["x"] - 2 * CELL, "y": seat_y, "w": 2 * CELL, "h": CELL}
            right = {"x": tunnel["x"] + tunnel["w"], "y": seat_y, "w": 2 * CELL, "h": CELL}
            tunnels += [
                tunnel,
                _table(f"u{n}_l", f"Тунель {n}, ліворуч", left, None, mint=False),
                _table(f"u{n}_r", f"Тунель {n}, праворуч", right, None, mint=False),
            ]
        elif match := PACKING.fullmatch(text):
            r, p = match.groups()
            box = sheet.table_box(row, col)
            packing.append(_table(f"p{r}_{p}", f"Упаковка {r}_{p}", box, None, mint=False))
        elif text == "Стелаж":
            n = len(racks) + 1
            racks.append(_item(f"rack-{n}", "rack", box, 1, {"label": f"Стелаж {n}"}))
        elif text == SEAT and RACK_FIRST_ROW <= row <= RACK_LAST_ROW:
            rack_seats.append((col, row, cols))

    # Each line's header is the belt behind its tables, on the side away from
    # the operators' column.
    belts: dict[str, dict[str, Any]] = {}
    for name, line in (("Балансир", balancer), ("Стрічка", strip)):
        if not line:
            continue
        top = min(t["y"] for t in line)
        bottom = max(t["y"] + t["h"] for t in line)
        x = max(t["x"] + t["w"] for t in line)
        belts[name] = _fixture(
            f"fixture-{'b' if name == 'Балансир' else 'l'}",
            "belt",
            name,
            {"x": x, "y": top, "w": CELL, "h": bottom - top},
        )

    # The seats between the racks, left column first, top to bottom; a table
    # centred in the gap.
    for n, (col, row, cols) in enumerate(sorted(rack_seats), start=1):
        gap = sheet.box(row, col, cols)
        box = {"x": gap["x"] + (gap["w"] - 2 * CELL) // 2, "y": gap["y"], "w": 2 * CELL, "h": CELL}
        racks.append(_table(f"u_s{n}", f"Стелаж, місце {n}", box, None, mint=False))

    unnamed: list[dict[str, Any]] = []
    for n, ref in enumerate(UNNAMED_BOXES, start=1):
        if not sheet.bordered(ref):
            sys.exit(f"The box {ref} on «{PREP_SHEET}» has no border -- has the sheet changed?")
        min_col, min_row, max_col, max_row = range_boundaries(ref)
        box = sheet.box(min_row, min_col, max_col - min_col + 1, max_row - min_row + 1)
        unnamed.append(_fixture(f"fixture-x{n}", "other", None, box))

    return [
        _zone("zone-b", "Балансир", "b", [*balancer, belts["Балансир"]]),
        belts["Балансир"],
        *balancer,
        _zone("zone-l", "Стрічка", "l", [*strip, belts["Стрічка"]]),
        belts["Стрічка"],
        *strip,
        _zone("zone-u", "Тунель", "u", tunnels + racks),
        *tunnels,
        *racks,
        _zone("zone-p", "Упаковка", "p", packing),
        *packing,
        *unnamed,
    ]


def _shift(items: list[dict[str, Any]], dx: int) -> list[dict[str, Any]]:
    return [{**item, "x": item["x"] + dx} for item in items]


def build(xlsx: Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx, read_only=False, data_only=True)
    for name in (FLOOR_SHEET, PREP_SHEET):
        if name not in wb.sheetnames:
            sys.exit(f"The workbook has no sheet «{name}» -- is this the hall workbook?")
    floor = floor_sheet(Sheet(wb[FLOOR_SHEET], FLOOR_WIDE))
    prep = prep_sheet(Sheet(wb[PREP_SHEET], PREP_WIDE))

    first = _bounds(floor, ROOM_PAD)
    second = _bounds(prep, ROOM_PAD)
    # The second room starts a corridor to the right of the first.
    dx = first["x"] + first["w"] + CORRIDOR_CELLS * CELL - second["x"]
    prep = _shift(prep, dx)
    second["x"] += dx
    top = min(first["y"], second["y"])
    for room in (first, second):
        room["h"] += room["y"] - top
        room["y"] = top

    def room(item_id: str, sheet: str, box: dict[str, int]) -> dict[str, Any]:
        payload = {"label": ROOM_LABELS[sheet], "material": "concrete", "thickness": "thick"}
        return _item(item_id, "room", box, -1, payload)

    items = [
        room("room-1", FLOOR_SHEET, first),
        room("room-2", PREP_SHEET, second),
        *floor,
        *prep,
    ]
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
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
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
    print(f"{args.out}: {len(items)} items")
    print("  by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(by_kind.items())))
    print(f"  tables: {len(tables)}, of which get a row on seeding: {len(minted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
