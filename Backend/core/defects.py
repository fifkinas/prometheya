"""What a defect record may say, in one place.

The plant knew how much it scrapped and nothing else — `work_logs.is_defect`
was a lone boolean, so «5% браку» in the Friday message was a number with no
handle on it. Two optional fields give it one: what went wrong, and where it
was caught.

The reasons are data (`defect_reasons`, edited by the director). The stages are
not: they are the production phases the plant already has, plus the inspection
bench, and a phase list that could be edited independently of `TaskType` would
drift from it within a month. So the stages are derived from `TaskType` here
and cannot fall out of step with it.

Both fields are optional, by owner decision on 18.08.2026: the amount is what
matters and everything else is not required. A foreman who cannot name the
cause must still be able to record the scrap — a required dropdown gets
answered with whatever sits at the top of it, and that answer then poisons the
analytics the field exists to feed.
"""

from database.models import TaskType

# Caught at the inspection bench rather than on a production phase. The one
# stage that is not a TaskType: nobody records output against it, so it can
# never come from the phase list itself.
QC_STAGE = "ВТК"

# The values stored in work_logs.defect_stage. TaskType's values are already
# the Ukrainian labels («Паяння»), and defect_stage stores the same strings for
# the same reason task_type does: every report prints them as they are.
DEFECT_STAGES: tuple[str, ...] = (*(task.value for task in TaskType), QC_STAGE)


def clean_reason(value: str | None) -> str | None:
    """Collapse whitespace; an empty choice is no choice."""
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


def is_known_stage(value: str) -> bool:
    return value in DEFECT_STAGES


def _summarise(entries: list[dict], field: str) -> str:
    """One cell's worth of «what was wrong», biggest count first.

    Empty when nothing was named -- «Не вказано» belongs in the analytics, where
    a director is counting how often the cause goes unrecorded, and not in a
    report column where it would be printed against every line of a plant that
    has not started filling the field in yet.
    """
    counts: dict[str, int] = {}
    for entry in entries:
        name = clean_reason(entry.get(field))
        if not name:
            continue
        counts[name] = counts.get(name, 0) + int(entry.get("amount") or 0)
    if not counts:
        return ""
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return ", ".join(f"{name} ({total})" for name, total in ranked)


def summarise_reasons(entries: list[dict]) -> str:
    """`[{"amount": 2, "reason": "Погана пайка"}, ...]` -> «Погана пайка (2)»."""
    return _summarise(entries, "reason")


def summarise_stages(entries: list[dict]) -> str:
    return _summarise(entries, "stage")


# Whose defect it is («П-5», owner 26.09.2026): the stage a defect was caused
# at, as the scan event of the person who did that work. The tester names the
# stage; the pack's own event of that stage names the person. «ВТК» and no
# stage at all name nobody — the tester found it and could not say where it
# came from, and a guess would charge somebody for it.
PRODUCER_EVENT: dict[str, str] = {
    TaskType.ASSEMBLY.value: "assembled",
    TaskType.WELDING.value: "welded",
    TaskType.SOLDERING.value: "soldered",
}


def producer_stage(defect_stage: str | None) -> str | None:
    """The scan stage whose person made the defect, or None when nobody is named."""
    if defect_stage is None:
        return None
    return PRODUCER_EVENT.get(defect_stage)
