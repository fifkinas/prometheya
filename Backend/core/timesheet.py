"""
Consolidating a day's timesheets into one record per worker.

Several foremen each keep their **own** shift row for the same date and mark
attendance for overlapping sets of workers, so one person can end the day with
two or three records that disagree. This module decides which one is paid.

It exists as one function because the rule was written twice -- once in the 17:40
automated export and once in the admin's on-demand export -- and the two copies
happened to agree. Nothing kept them agreeing. They are the same day's payroll
figures in two documents, and the failure mode of a divergence is not a crash but
two different numbers, each looking authoritative.

The rule, and why it is this way:

* **The smallest figure on the table wins, always** (owner decision, 18.08.2026).
  Whoever entered it -- a foreman on a tablet or «Директор» in the panel -- and
  whenever their shift happened to be submitted. Two foremen who disagree get resolved in
  the company's favour and the difference is raised with a person, rather than
  the system quietly paying the higher claim.
* **Absence is zero hours, and zero is the smallest figure there is.** One
  foreman marking «Відгул» settles the day downwards even when another marked
  the person present for nine hours. This replaced "presence comes from the most
  recently submitted record", which handed the answer to whoever pressed
  «Здати зміну» last -- and `submitted_at` is the shift's submit time, not
  the moment anyone looked at the worker, so the winner was arbitrary.
* **Among records that all say present, the lowest hours are paid.**
* `submitted_at` now breaks exactly one tie: which *reason* an absence carries.
  «Лікарняний» against «Прогул» is a signature rather than a quantity, and a
  minimum over signatures means nothing -- so the most recent statement wins.

* **A director's locked mark is not another vote.** The override button
  («Перезаписати явку в усіх бригадирів») writes one value into every foreman's
  shift and stamps `locked_at`; that is a settled dispute, so it is returned as
  it stands and the minimum is not consulted. It is the single exception to the
  rule above, and it exists because without it the override did not survive: the
  next `/sync-shift` from a foreman's tablet wrote his own mark back over it.

* **A deliberate mark outranks an auto one.** A foreman cannot mark himself: his
  own roster excludes him, and submitting his shift writes an *auto* presence
  record (`is_auto`) for him instead. That row is a side effect of pressing
  "submit", not a person's judgement about him -- so whenever anyone has marked
  him by hand, the auto record is discarded before the rules above run,
  whichever order the shifts were submitted in. Alone, it stands: a foreman who
  submitted and about whom nobody said otherwise was there.
"""

from typing import Any


def manual_records(records: list[dict]) -> list[dict]:
    """
    The records a person actually entered, or all of them if nobody did.

    Auto rows (`is_auto` truthy) are written by the act of a foreman submitting
    his own shift. One deliberate mark from anyone -- an absence above all --
    must beat the auto default regardless of submit order, so the pool the
    consolidation rules run over drops auto rows whenever a manual one exists.
    Kept here, next to the rules it feeds: a caller filtering auto rows itself
    is the same divergence risk as a caller copying the merge.
    """
    manual = [r for r in records if not r.get("is_auto")]
    return manual or records


def _absent(reason: str | None) -> dict:
    """An absent day, with the hours forced to zero.

    Absence and a leftover hours value coexist in the data -- a foreman flips
    the switch without clearing the 9 that was already in the row -- so the
    zero is asserted here rather than read from the record.
    """
    return {"is_present": False, "hours": 0, "minutes": 0, "absence_reason": reason}


def locked_record(records: list[dict]) -> dict | None:
    """The director's settled mark for the day, if there is one.

    Locked rows all carry the same values -- override_day_attendance writes one
    decision into every shift of the date in a single statement -- so picking
    the most recent stamp is a tie-break among equals, not a choice. It matters
    only when the director overrode twice.
    """
    locked = [r for r in records if r.get("locked_at")]
    if not locked:
        return None
    return max(locked, key=lambda r: r["locked_at"])


def consolidate_attendance(records: list[dict]) -> dict | None:
    """
    One worker's records for a day -> the record that is paid.

    Each input record needs `is_present`, `hours`, `minutes`, `absence_reason`
    and `submitted_at`, and may carry `locked_at`. `submitted_at` must already be
    timezone-aware (see `core.timeutils.as_aware`): a naive value alongside a
    timestamptz raises TypeError from the comparison, which is how a shift with
    no `submitted_at` used to take the whole evening export down.

    Returns None for an empty input so a caller cannot mistake "nobody submitted
    anything" for "everybody was absent".
    """
    if not records:
        return None

    pool = manual_records(records)

    # The director settled this day by hand. Not a vote to be minimised against
    # the others -- the whole point of the button is that it is final.
    settled = locked_record(pool)
    if settled is not None:
        if not settled["is_present"]:
            return _absent(settled.get("absence_reason"))
        return {
            "is_present": True,
            "hours": settled["hours"] or 0,
            "minutes": settled["minutes"] or 0,
            "absence_reason": None,
        }

    # Zero hours is the smallest figure any record can carry, so a single
    # absence settles the day regardless of who else marked the person present
    # and regardless of submit order.
    absent = [r for r in pool if not r["is_present"]]
    if absent:
        # The reason is a signature, not a quantity: no minimum exists over
        # «Лікарняний» and «Прогул», so the most recent statement carries it.
        latest_absent = max(absent, key=lambda r: r["submitted_at"])
        return _absent(latest_absent.get("absence_reason"))

    # Everyone who marked at all says present; pay the lowest claim.
    lowest = min(pool, key=lambda r: (r["hours"] or 0, r["minutes"] or 0))
    return {
        "is_present": True,
        "hours": lowest["hours"] or 0,
        "minutes": lowest["minutes"] or 0,
        # No absence, so no reason to carry: a stale reason next to «Так» in the
        # export column reads as a contradiction.
        "absence_reason": None,
    }


def records_disagree(records: list[dict]) -> bool:
    """
    Whether a worker's records for the day actually conflict.

    Compared on the fields that change what is paid, so two foremen who both
    entered 8h00 do not count as a conflict merely for being two rows. Feeds the
    "перевірте розбіжності" warning on the export, which is the only signal a
    person gets that the consolidation above had to make a choice.
    """
    # Same pool as consolidate_attendance: an auto row next to a manual one is
    # not two people disagreeing, it is the submit button next to a person.
    pool = manual_records(records)

    # A day the director locked is a dispute that has been settled. The rows
    # underneath may still differ -- the override writes over them, but a
    # foreman's later live mark lands beside it -- and reporting that as an open
    # disagreement would send the director back to a decision they already made.
    if locked_record(pool) is not None:
        return False

    seen: set[Any] = set()
    for r in pool:
        if r["is_present"]:
            seen.add((True, r["hours"] or 0, r["minutes"] or 0, None))
        else:
            seen.add((False, 0, 0, r.get("absence_reason")))
    return len(seen) > 1
