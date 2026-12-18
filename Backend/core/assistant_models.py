"""The panel assistant's three presets, and the levels of thought they are made of.

«ПМ-3», plan P-214 A1 (it replaces «ПМ-2e»'s pickers «Модель» and
«Рівень роздумів», which leave the composer for everybody). A preset is a
model FAMILY and a level; the family is resolved to a model id when the
question is asked (`services/assistant_catalog.current_models`), from the
table `assistant_models`, so a newer model of the family is one press on
«Система», never a migration (A4).

    «Повсякденні задачі»  - Sonnet, «Високий»
    «Інженерні рішення»   - Opus, «Дуже високий»
    «Найскладніші задачі» - Fable, «Максимальний»

The levels are the API's effort values (`output_config.effort`, GA, no beta
header), which all three current models accept, read from the `claude-api`
skill (SKILL.md «Thinking & Effort»). Thinking is never named in the
request: on all three an omitted `thinking` runs adaptive.

Each preset carries the answer's limit in seconds: the limits of «ПМ-2e»'s
table for the same pair (Sonnet «Високий» 90, Opus «Дуже високий» 180, Fable
«Максимальний» 420), which the composer shows as «до 3 хв» until a preset has
answers of its own. An answer that searches the internet adds
`WEB_EXTRA_SECONDS`. A pending answer is swept at twice its own limit.
"""

import re
from dataclasses import dataclass

LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
LEVEL_NAMES: dict[str, str] = {
    "low": "Низький",
    "medium": "Середній",
    "high": "Високий",
    "xhigh": "Дуже високий",
    "max": "Максимальний",
}
DEFAULT_LEVEL = "medium"

FAMILIES: tuple[str, ...] = ("sonnet", "opus", "fable")

# The shape of an API model id, the same in the schema's CHECKs.
MODEL_ID = re.compile(r"^claude-[a-z0-9.-]{1,60}$")

# Seconds an internet answer has beyond its preset's limit: its searches run
# inside the service's own requests.
WEB_EXTRA_SECONDS = 120
# The limit of an answer stored with no preset (before «ПМ-3»).
LEGACY_SECONDS = 60

# The ceiling on one request's output. Thinking counts toward it, and the two
# upper levels think the most, so they get 32 000 (A8). A request that large
# may run longer than the SDK lets a request wait without streaming, so it is
# streamed (`STREAMED_ABOVE`); the lower levels keep the plain request.
MAX_TOKENS: dict[str, int] = {
    "low": 8000,
    "medium": 8000,
    "high": 16000,
    "xhigh": 32000,
    "max": 32000,
}
STREAMED_ABOVE = 16000


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    family: str
    effort: str
    # The answer's limit in seconds, without the internet's share.
    seconds: int


PRESETS: tuple[Preset, ...] = (
    Preset("everyday", "Повсякденні задачі", "sonnet", "high", 90),
    Preset("engineering", "Інженерні рішення", "opus", "xhigh", 180),
    Preset("hardest", "Найскладніші задачі", "fable", "max", 420),
)
BY_PRESET: dict[str, Preset] = {preset.id: preset for preset in PRESETS}
PRESET_IDS: tuple[str, ...] = tuple(preset.id for preset in PRESETS)
DEFAULT_PRESET = "everyday"
# The first preset's: the price lines under the others say how many times dearer.
BASE_PRESET = PRESETS[0].id
# The presets the month's limit stops at 100 %; the first works on to 120 % (A5).
STOPPED_AT_LIMIT = frozenset({"engineering", "hardest"})
# The preset with its own count a day per person («Найскладніших задач за день»).
COUNTED_PRESET = "hardest"
LONGEST_SECONDS = max(preset.seconds for preset in PRESETS) + WEB_EXTRA_SECONDS

# The schema's lists, written from the table (database/models.py).
LEVELS_SQL = ", ".join(f"'{level}'" for level in LEVELS)
PRESETS_SQL = ", ".join(f"'{preset_id}'" for preset_id in PRESET_IDS)
FAMILIES_SQL = ", ".join(f"'{family}'" for family in FAMILIES)
MODEL_ID_SQL = "'^claude-[a-z0-9.-]{1,60}$'"

# The names of the models an answer could be made with before «ПМ-3», for the
# line under such an answer («Opus 5.5 · високий»).
LEGACY_NAMES: dict[str, str] = {
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-opus-5-5": "Opus 5.5",
    "claude-fable-5-2": "Fable 5.2",
}

UNKNOWN_PRESET = (
    "Набір асистента не вибрано або такого набору немає. Оновіть сторінку і виберіть "
    "«Повсякденні задачі», «Інженерні рішення» або «Найскладніші задачі»."
)


def level_word(level: str) -> str:
    """The level as the answer's line writes it: «високий»."""
    return LEVEL_NAMES[level].lower()


def made_with(model: str | None, effort: str | None) -> str | None:
    """«Opus 5.5 · високий» for an answer of before «ПМ-3», or None."""
    name = LEGACY_NAMES.get(model or "")
    if name is None or effort not in LEVEL_NAMES:
        return None
    return f"{name} · {level_word(effort)}"


def limit_seconds(preset: str | None, web: bool) -> int:
    """The answer's own limit: its preset's, plus the internet's share for a web answer."""
    known = BY_PRESET.get(preset or "")
    base = known.seconds if known is not None else LEGACY_SECONDS
    return base + (WEB_EXTRA_SECONDS if web else 0)


def streamed(effort: str) -> bool:
    """Whether a request at this level goes out streamed (A8)."""
    return MAX_TOKENS[effort] > STREAMED_ABOVE
