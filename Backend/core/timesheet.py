# -*- coding: utf-8 -*-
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

* **Presence comes from the most recently submitted record.** A foreman who
  submits later has seen more of the day -- somebody sent home at noon is marked
  absent by whoever closes last.
* **Hours come from the lowest figure among the records that say present.** The
  conservative direction is deliberate: two foremen who disagree get resolved in
  the company's favour and the difference is raised with a person, rather than
  the system quietly paying the higher claim.
* **Absent means zero hours**, whatever any record's `hours` column says. Absence
  and a leftover hours value coexist in the data.

The subtlety worth naming: when the latest record says present but an earlier one
said absent, the minimum is taken over the *present* records only. Otherwise the
absent record's zero hours would win and a worker who was there all day would be
paid nothing -- with the timesheet still showing them present.
"""
from typing import Any, Optional


def consolidate_attendance(records: list[dict]) -> Optional[dict]:
    """
    One worker's records for a day -> the record that is paid.

    Each input record needs `is_present`, `hours`, `minutes`, `absence_reason` and
    `submitted_at`. `submitted_at` must already be timezone-aware (see
    `core.timeutils.as_aware`): a naive value alongside a timestamptz raises
    TypeError from the sort, which is how a shift with no `submitted_at` used to
    take the whole evening export down.

    Returns None for an empty input so a caller cannot mistake "nobody submitted
    anything" for "everybody was absent".
    """
    if not records:
        return None

    ordered = sorted(records, key=lambda r: r["submitted_at"], reverse=True)
    latest = ordered[0]

    if not latest["is_present"]:
        return {
            "is_present": False,
            "hours": 0,
            "minutes": 0,
            "absence_reason": latest.get("absence_reason"),
        }

    present = [r for r in ordered if r["is_present"]]
    # Non-empty by construction -- `latest` is in it. Kept explicit so that a
    # future change to the branch above cannot turn this into an IndexError on a
    # payroll path.
    lowest = min(present, key=lambda r: (r["hours"] or 0, r["minutes"] or 0))
    return {
        "is_present": True,
        "hours": lowest["hours"] or 0,
        "minutes": lowest["minutes"] or 0,
        # Carried from the latest record, not from the one that set the hours:
        # a reason belongs to the most recent statement about the person.
        "absence_reason": latest.get("absence_reason"),
    }


def records_disagree(records: list[dict]) -> bool:
    """
    Whether a worker's records for the day actually conflict.

    Compared on the fields that change what is paid, so two foremen who both
    entered 8h00 do not count as a conflict merely for being two rows. Feeds the
    "перевірте розбіжності" warning on the export, which is the only signal a
    person gets that the consolidation above had to make a choice.
    """
    seen: set[Any] = set()
    for r in records:
        if r["is_present"]:
            seen.add((True, r["hours"] or 0, r["minutes"] or 0, None))
        else:
            seen.add((False, 0, 0, r.get("absence_reason")))
    return len(seen) > 1
