"""The models the panel's assistant answers with, and how deeply each may think.

«ПМ-2e», plan P-198 D2. ONE table, read by everything that needs it: the
composer's «Модель» and «Рівень роздумів» and the «Система» card (through
`api/routers/assistant.py`), the server's check of every asked pair
(`services/assistant.py`), each answer's time limit and token ceiling, the
line under an answer, and the schema's CHECK constraints
(`database/models.py`; the migration of «ПМ-2e» froze the same lists).

A row: the API's model id, the name a person reads, and for every level of
thought the model accepts, the answer's limit in seconds. No Haiku, ever (the
owner's rule, 05.10.2026).

The levels are the API's effort values (`output_config.effort`, GA, no beta
header): Sonnet 5.5, Opus 5.5 and Fable 5.2 each accept all five, read from
the `claude-api` skill (SKILL.md «Thinking & Effort»; shared/model-migration.md,
the sections on Sonnet 5.5, Opus 5.5 and Fable 5.2). Thinking is never named in
the request: on all three, an omitted `thinking` runs adaptive, and the effort
is the one control.

The limits are a hypothesis («ПМ-2e» D2): today's pair, Sonnet 5.5 at
«Середній», keeps today's 60 seconds; a stronger model or a higher level
thinks longer, so it gets more. An answer that searches the internet adds
`WEB_EXTRA_SECONDS`, which keeps today's 180 for today's pair. A pending
answer is swept at twice its own limit.

Who may pick what (the allowance): a holder of `manage_assistant` any pair of
the table; everybody else the card's model and the models ticked in
«Моделі для всіх», at the levels from «Середній» up to
«Найвищий рівень для всіх» (only that one, if the card sets it lower).
D2 ships the card at today's model and «Середній» «so nothing changes for
anybody until the card is edited»: counted from «Низький», that default
would already be two choices and a picker on everybody's composer, so the
plain allowance starts at today's level. The server checks every asked pair
against it; a client's string never reaches a request unchecked.
"""

from dataclasses import dataclass

from core.errors import ForbiddenError, ValidationError

LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
LEVEL_NAMES: dict[str, str] = {
    "low": "Низький",
    "medium": "Середній",
    "high": "Високий",
    "xhigh": "Дуже високий",
    "max": "Максимальний",
}
DEFAULT_LEVEL = "medium"
DEFAULT_MODEL = "claude-sonnet-5-5"

# Seconds an internet answer has beyond its pair's limit: its searches run
# inside the service's own requests (today: 60 + 120 = 180).
WEB_EXTRA_SECONDS = 120
# The limit of an answer stored with no pair (before «ПМ-2e»): today's.
LEGACY_SECONDS = 60

# The ceiling on one request's output. Thinking counts toward it, and a higher
# level thinks more per turn (shared/model-migration.md, Opus 5.5: «Set
# `max_tokens` with room for the thinking as well as the reply»), so the upper
# three levels get twice today's ceiling; low and medium keep today's 8000,
# which is today's request byte for byte. 16 000 stays under the size the
# skill names for a request made without streaming.
MAX_TOKENS: dict[str, int] = {
    "low": 8000,
    "medium": 8000,
    "high": 16000,
    "xhigh": 16000,
    "max": 16000,
}


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    # Level -> the answer's limit in seconds; the keys are the levels it accepts.
    limits: dict[str, int]

    @property
    def levels(self) -> tuple[str, ...]:
        return tuple(level for level in LEVELS if level in self.limits)


MODELS: tuple[Model, ...] = (
    Model(
        "claude-sonnet-5-5",
        "Sonnet 5.5",
        {"low": 60, "medium": 60, "high": 90, "xhigh": 150, "max": 240},
    ),
    Model(
        "claude-opus-5-5",
        "Opus 5.5",
        {"low": 60, "medium": 90, "high": 120, "xhigh": 180, "max": 300},
    ),
    Model(
        "claude-fable-5-2",
        "Fable 5.2",
        {"low": 90, "medium": 120, "high": 180, "xhigh": 300, "max": 420},
    ),
)
BY_ID: dict[str, Model] = {model.id: model for model in MODELS}
MODEL_IDS: tuple[str, ...] = tuple(model.id for model in MODELS)
LONGEST_SECONDS = max(max(model.limits.values()) for model in MODELS) + WEB_EXTRA_SECONDS

# The schema's lists, written from the table (database/models.py).
MODEL_IDS_SQL = ", ".join(f"'{model_id}'" for model_id in MODEL_IDS)
LEVELS_SQL = ", ".join(f"'{level}'" for level in LEVELS)

UNKNOWN_MODEL = "Такої моделі асистент не знає. Виберіть модель зі списку «Модель»."
UNKNOWN_LEVEL = (
    "Модель {name} не має такого рівня роздумів. Виберіть рівень зі списку «Рівень роздумів»."
)
MODEL_NOT_YOURS = (
    "Модель {name} вам недоступна. Виберіть модель зі списку «Модель» або попросіть того, "
    "хто налаштовує асистента, додати її в «Моделі для всіх»."
)
LEVEL_NOT_YOURS = (
    "Рівень роздумів «{level}» вам недоступний: для всіх відкрито {allowed}. "
    "Виберіть рівень зі списку «Рівень роздумів»."
)
UNKNOWN_PUBLIC_MODEL = (
    "У «Моделі для всіх» є модель, якої асистент не знає. Позначте моделі зі списку."
)
UNKNOWN_TOP_LEVEL = (
    "Такого рівня роздумів немає. Виберіть рівень зі списку «Найвищий рівень для всіх»."
)


def rank(level: str) -> int:
    return LEVELS.index(level)


def level_word(level: str) -> str:
    """The level as the answer's line writes it: «високий»."""
    return LEVEL_NAMES[level].lower()


def made_with(model: str | None, effort: str | None) -> str | None:
    """«Opus 5.5 · високий», or None for a row without a pair the table knows."""
    known = BY_ID.get(model or "")
    if known is None or effort is None or effort not in known.limits:
        return None
    return f"{known.name} · {level_word(effort)}"


def limit_seconds(model: str | None, effort: str | None, web: bool) -> int:
    """The answer's own limit: its pair's, plus the internet's share for a web answer."""
    known = BY_ID.get(model or "")
    base = LEGACY_SECONDS
    if known is not None and effort is not None and effort in known.limits:
        base = known.limits[effort]
    return base + (WEB_EXTRA_SECONDS if web else 0)


def allowance(
    card_model: str, public_models: list[str], top_level: str, can_manage: bool
) -> list[tuple[Model, tuple[str, ...]]]:
    """What this person may pick: each model with its levels, in the table's order."""
    if can_manage:
        return [(model, model.levels) for model in MODELS]
    allowed = {card_model, *public_models}
    top = rank(top_level) if top_level in LEVELS else rank(DEFAULT_LEVEL)
    floor = min(top, rank(DEFAULT_LEVEL))
    picks: list[tuple[Model, tuple[str, ...]]] = []
    for model in MODELS:
        if model.id not in allowed:
            continue
        levels = tuple(level for level in model.levels if floor <= rank(level) <= top)
        if levels:
            picks.append((model, levels))
    return picks


def _level_for(levels: tuple[str, ...]) -> str:
    """«Середній» when it is among `levels`, else the highest below it, else the lowest."""
    below = [level for level in levels if rank(level) <= rank(DEFAULT_LEVEL)]
    return below[-1] if below else levels[0]


def default_pair(card_model: str, picks: list[tuple[Model, tuple[str, ...]]]) -> tuple[str, str]:
    """The pair of an ask that names none: the card's model at «Середній».

    Clamped to what the person may pick: under a lower ceiling in
    «Найвищий рівень для всіх» the highest level they have. The card's model
    is always among a person's picks with at least one level, so the last
    two returns are the schema's guarantee, not paths the service takes.
    """
    levels_of = {model.id: levels for model, levels in picks}
    if card_model in levels_of:
        return card_model, _level_for(levels_of[card_model])
    if picks:
        return picks[0][0].id, _level_for(picks[0][1])
    return DEFAULT_MODEL, DEFAULT_LEVEL


def resolve(
    card_model: str,
    public_models: list[str],
    top_level: str,
    can_manage: bool,
    model: str | None,
    effort: str | None,
) -> tuple[str, str]:
    """The pair an answer is made with: the table's own ids, checked, never the client's string.

    Absent, either half is the default's (`default_pair`), so an ask that
    names neither is today's request. A model or a level the table does not
    know is refused (422), and so is a pair outside the person's allowance
    (403), each with a sentence that names the cause and the repair.
    """
    picks = allowance(card_model, public_models, top_level, can_manage)
    default_model, default_level = default_pair(card_model, picks)
    known = BY_ID.get(model if model is not None else default_model)
    if known is None:
        raise ValidationError(UNKNOWN_MODEL, code="model")
    levels_of = {pick.id: levels for pick, levels in picks}
    if known.id not in levels_of:
        raise ForbiddenError(MODEL_NOT_YOURS.format(name=known.name), code="model_not_allowed")
    allowed = levels_of[known.id]
    if effort is None:
        return known.id, default_level if default_level in allowed else _level_for(allowed)
    if effort not in known.limits:
        raise ValidationError(UNKNOWN_LEVEL.format(name=known.name), code="level")
    if effort not in allowed:
        words = ", ".join(f"«{LEVEL_NAMES[level]}»" for level in allowed)
        raise ForbiddenError(
            LEVEL_NOT_YOURS.format(level=LEVEL_NAMES[effort], allowed=words),
            code="level_not_allowed",
        )
    return known.id, effort


def check_card(model: str, public_models: list[str] | None, top_level: str | None) -> None:
    """The «Система» card's three pick fields, each one the table knows; else a 422.

    The schema refuses the same (its CHECKs), but its sentence would name the
    whole list; this one names the field to fix.
    """
    if model not in BY_ID:
        raise ValidationError(UNKNOWN_MODEL, code="model")
    if public_models is not None and any(model_id not in BY_ID for model_id in public_models):
        raise ValidationError(UNKNOWN_PUBLIC_MODEL, code="public_models")
    if top_level is not None and top_level not in LEVELS:
        raise ValidationError(UNKNOWN_TOP_LEVEL, code="public_max_effort")
