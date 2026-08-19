"""
Consolidating a day's output into one figure per worker and job.

The counterpart to core/timesheet.py, and it exists for the same reason: several
foremen keep their own shift row for the same date, and a worker can appear in
more than one of them. The timesheet module decides what is paid; this one
decides what was made.

It replaces an `+=` inside the evening export that had no counterpart anywhere
else. Two foremen who both recorded the same person's forty batteries produced
eighty in the report -- a number nobody entered, growing with how many people
happened to be watching that worker. The same expression was repeated in the
phase chart, so the director's screen inflated identically and agreed with the
report, which is what kept it invisible.

The rule, and why it is this way:

* **Inside one shift the rows add up.** A foreman records ten before lunch and
  fifteen after; that is twenty-five of the same work, entered twice because the
  day is long, not because anyone disagreed.
* **Across shifts they do not.** Two foremen filing the same (worker, item, task)
  is a disagreement, and the answer is the smallest figure on the table -- the
  same conservative direction the timesheet takes, decided by the owner on
  18.08.2026 and for the same reason: resolve in the company's favour and raise
  the difference with a person, rather than quietly counting the higher claim.
* **Least good, most defect.** Each column is minimised in the direction that
  makes the day smaller, independently. `min(good)` with `max(defect)` can land
  below what any single foreman claimed, which is intended: a disagreement about
  output is the one case where the report should be the least flattering reading
  of what happened, and the disagreement itself is surfaced separately.
* **Defect subtracts from output** (owner decision, 18.08.2026). Forty recorded
  with three defective is thirty-seven of production. Before this, defect rows
  were counted as ordinary output in the daily report -- there was no `is_defect`
  filter in the export at all -- so the shop's figures counted its own scrap.

`good`, `defect` and `net` are all reported. Netting alone would leave the plant
unable to answer «скільки браку», which is the question this batch was raised on.
"""

from typing import Any

# A row that has never been marked either way is good output. `is_defect` is
# nullable in the schema and years of rows predate it -- the same NULL-safety
# every reader of that column needs (invariant 4).
_DEFECT_KEYS = ("is_defect",)


def _is_defect(row: dict) -> bool:
    return any(row.get(k) is True for k in _DEFECT_KEYS)


def consolidate_output(rows: list[dict]) -> dict[Any, dict]:
    """
    One day's raw output rows -> one figure per (worker, item, task).

    Each input row needs `key` (whatever identifies the job -- the callers use a
    (worker, label, task) tuple), `shift_id`, `amount`, and `is_defect`. Anything
    else on the row is carried through from the first row seen for that key, so
    callers can hang display fields off it without this function knowing them.

    Returns `{key: {**row_fields, "good", "defect", "net", "defect_shift_id"}}`.

    `defect_shift_id` names the shift whose scrap total won the `max` — the one
    reading the merged defect figure came from. Only the quality analytics uses
    it, to attribute that figure to the reasons that shift actually recorded:
    without it a breakdown by cause would have to add up every foreman's rows
    and would stop summing to the total it breaks down.
    """
    # {key: {shift_id: {"good": int, "defect": int}}} -- the two-level shape IS
    # the rule. Flattening it is what produced the doubled figures.
    per_shift: dict[Any, dict[Any, dict[str, int]]] = {}
    carried: dict[Any, dict] = {}

    for row in rows:
        key = row["key"]
        if key not in carried:
            carried[key] = {k: v for k, v in row.items() if k not in ("key", "shift_id", "amount")}
            # These three describe the ROW that was merged, not the merged
            # figure. Carrying them would let a reader believe a whole
            # (worker, job) line was scrap because its first row happened to be.
            for row_only in ("is_defect", "defect_reason", "defect_stage"):
                carried[key].pop(row_only, None)
            per_shift[key] = {}

        bucket = per_shift[key].setdefault(row["shift_id"], {"good": 0, "defect": 0})
        amount = int(row["amount"] or 0)
        if _is_defect(row):
            bucket["defect"] += amount
        else:
            bucket["good"] += amount

    consolidated: dict[Any, dict] = {}
    for key, shifts in per_shift.items():
        buckets = list(shifts.values())
        good = min(b["good"] for b in buckets)
        # Sorted by shift id after the count so two foremen who recorded the
        # same scrap always yield the same winner: the breakdown by cause is
        # read next to the total, and a chart that reshuffles between two
        # identical requests reads as data changing under the director.
        defect_shift_id = max(sorted(shifts), key=lambda sid: shifts[sid]["defect"])
        defect = shifts[defect_shift_id]["defect"]
        consolidated[key] = {
            **carried[key],
            "good": good,
            "defect": defect,
            "defect_shift_id": defect_shift_id,
            # Floored at zero: more defects than output is a data-entry mistake,
            # and a negative count in a production report is not a useful way to
            # report it. The two raw figures sit right beside it, so nothing is
            # hidden by the floor.
            "net": max(0, good - defect),
        }

    return consolidated


def defect_rate(good_or_net: int, defect: int) -> float:
    """Defect share as a percentage of everything built, rounded to one place.

    The denominator is total production (net + defect), not the net figure: three
    bad out of forty built is 7.5%, and dividing by the thirty-seven that
    survived would report 8.1% -- a rate that drifts upward the worse the day
    was, which is the opposite of what a quality figure should do.
    """
    total = good_or_net + defect
    if total <= 0:
        return 0.0
    return round(defect * 100 / total, 1)
