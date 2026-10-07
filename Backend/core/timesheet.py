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

* **The smallest figure on the table wins, by default** (owner decision,
  18.08.2026). Whoever entered it -- a foreman on a tablet or «Директор» in the
  panel -- and whenever their shift happened to be submitted. Two foremen who
  disagree get resolved in the company's favour and the difference is raised
  with a person, rather than the system quietly paying the higher claim.
* **Absence is zero hours, and zero is the smallest figure there is.** One
  foreman marking «Відгул» settles the day downwards even when another marked
  the person present for nine hours. This replaced "presence comes from the most
  recently submitted record", which handed the answer to whoever pressed
  «Здати зміну» last -- and `submitted_at` is the shift's submit time, not
  the moment anyone looked at the worker, so the winner was arbitrary.
* **Among records that all say present, the lowest hours are paid.**
* **Which reason an absence carries is a priority, not a clock** («Р-22», owner
  #32, 20.09.2026): «Лікарняний» before «Відпустка» before «Відгул» before
  «Прогул». A reason is a signature rather than a quantity, so no minimum
  exists over it; until that evening the most recently submitted statement
  carried it, which put the answer back in the hands of whoever pressed
  «Здати зміну» last. A documented absence outranks an undocumented one --
  the rule payroll systems apply to a doubly-marked day. `submitted_at` breaks
  a tie only between two statements of the same reason.
* **Both halves are a setting, not a constant** (the same decision). The
  director may turn the hours rule round -- the *highest* claim paid, so one
  foreman's presence outweighs another's absence -- and reorder the four
  reasons, from «Система» → «Правила злиття явки». `MergeRule` is what every
  caller hands in; `DEFAULT_RULE` is the owner's own order and is what the
  settings row is seeded with, so a database without the row pays exactly as
  the plant did before the card existed.

* **A director's locked mark is not another vote.** The override button
  («Перезаписати явку в усіх бригадирів») writes one value into every foreman's
  shift that holds the person (else the actor's own, «Х-8») and stamps
  `locked_at`; that is a settled dispute, so it is returned as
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

from dataclasses import dataclass
from typing import Any

# The four absence reasons, in the owner's order of 20.09.2026: a sick note
# outranks leave, leave outranks a day off, and truancy -- nobody's statement
# at all -- comes last. The codes are the ones the tablet writes.
ABSENCE_REASONS: tuple[str, ...] = ("sick", "vacation", "personal", "truancy")

# What each reason is called where a person reads the rule: the settings card's
# journal line. The export and the panel keep their own label tables.
ABSENCE_LABELS: dict[str, str] = {
    "sick": "Лікарняний",
    "vacation": "Відпустка",
    "personal": "Відгул",
    "truancy": "Прогул",
}

# How two present claims are settled: the lower one paid, or the higher.
HOURS_RULES: tuple[str, ...] = ("lowest", "highest")

# What an absence with no reason written reads as. Not a new rule: the export,
# the payments grid and the director's override all read a missing reason as
# «Прогул» already, so it takes truancy's place in the priority too.
MISSING_REASON = "truancy"


@dataclass(frozen=True)
class MergeRule:
    """How a day's disagreeing records are settled.

    `hours_rule` is `lowest` or `highest`; `absence_order` is the four codes of
    `ABSENCE_REASONS`, most important first. Built by
    `services.merge_settings.load_rule` from the one settings row; the default
    is the owner's own rule, so a caller that has no database at hand -- a test,
    a pure helper -- pays the way the plant pays by default.
    """

    hours_rule: str = "lowest"
    absence_order: tuple[str, ...] = ABSENCE_REASONS


DEFAULT_RULE = MergeRule()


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
    decision into every shift of the date that holds the person, in a single
    statement («Х-8», 07.10.2026: no longer into shifts that never had them) --
    so picking the most recent stamp is a tie-break among equals, not a choice.
    It matters only when the director overrode twice.
    """
    locked = [r for r in records if r.get("locked_at")]
    if not locked:
        return None
    return max(locked, key=lambda r: r["locked_at"])


def _absence_by_priority(absent: list[dict], order: tuple[str, ...]) -> dict:
    """The absence whose reason stands first in `order`.

    A reason the order does not name -- a word typed before the codes were
    fixed -- ranks after all four: the director ordered the reasons he knows,
    and an unknown one cannot jump the queue. Two statements of the same reason
    fall back to the most recent, which is the only thing submit time still
    decides.
    """
    rank = {code: place for place, code in enumerate(order)}
    newest_first = sorted(absent, key=lambda r: r["submitted_at"], reverse=True)
    # min() keeps the first of equals, and the list is newest first.
    return min(
        newest_first,
        key=lambda r: rank.get(r.get("absence_reason") or MISSING_REASON, len(order)),
    )


def consolidate_attendance(records: list[dict], rule: MergeRule = DEFAULT_RULE) -> dict | None:
    """
    One worker's records for a day -> the record that is paid.

    Each input record needs `is_present`, `hours`, `minutes`, `absence_reason`
    and `submitted_at`, and may carry `locked_at`. `submitted_at` must already be
    timezone-aware (see `core.timeutils.as_aware`): a naive value alongside a
    timestamptz raises TypeError from the comparison, which is how a shift with
    no `submitted_at` used to take the whole evening export down.

    `rule` is the director's setting (see the module docstring); every caller
    that pays or reports loads it once per request and hands the same one in,
    so the export, the grid and the live board cannot settle one day two ways.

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
        return _paid(settled)

    absent = [r for r in pool if not r["is_present"]]
    present = [r for r in pool if r["is_present"]]

    def claim(r: dict) -> tuple[int, int]:
        return (r["hours"] or 0, r["minutes"] or 0)

    if rule.hours_rule == "highest":
        # The higher claim is paid, and any presence is higher than an absence:
        # zero hours is the smallest figure a record can carry.
        if present:
            return _paid(max(present, key=claim))
        return _absent(_absence_by_priority(absent, rule.absence_order).get("absence_reason"))

    # Zero hours is the smallest figure any record can carry, so a single
    # absence settles the day regardless of who else marked the person present
    # and regardless of submit order.
    if absent:
        return _absent(_absence_by_priority(absent, rule.absence_order).get("absence_reason"))

    # Everyone who marked at all says present; pay the lowest claim.
    return _paid(min(pool, key=claim))


def _paid(record: dict) -> dict:
    """A present day as it is paid."""
    return {
        "is_present": True,
        "hours": record["hours"] or 0,
        "minutes": record["minutes"] or 0,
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
