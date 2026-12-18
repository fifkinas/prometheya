"""Names and layers of a model's parts as data («Р-25g-a»): the rules, the labels, the publish.

The tuning screen («Р-25g-b») lets a director name a group of parts and move
it to another layer without a CAD re-export or a deploy. What he types is a
row of `part_rules`: for the whole plant, keyed by the CAD name (q1 a, owner
07.11.2026 — a name typed for a CAD-named part applies plant-wide unless
«лише для цього виробу» narrows it), or for one card, keyed by the name, by
the CAD appearance `[Color …]` of a nameless body, or by one node of one
file. A saved rule is a DRAFT: the tables keep the confirmed file until
«Показувати на столах: N змін» publishes, and then the saved GLB is rewritten
once (`catalog_media_service.restamp`), with a new `sha256` and so a new
`?v=` — the station's next read draws the new names, from the file.

Every create, replace and retire is one «Каталог» journal line at once, in
the shape «було → стало» (concept §9 ★: a draft is already somebody's
decision). Nothing is deleted: a replaced or withdrawn rule is retired.

Who may: the card's write right (`catalog_media._assert_may_write`; a battery
is MANAGE_SYSTEM), and MANAGE_SYSTEM for the plant's dictionary and the
layer labels. The station reads nothing new here.

The slow part — decompressing and classifying a saved model of up to 16 MB —
runs in a thread (invariant 21); every read of the rules is bounded.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import battery_layers, stage_views
from core.errors import ConflictError, NotFoundError, ValidationError
from core.glb import mesh_node_indices
from core.plural import plural
from core.timeutils import to_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    CatalogMedia,
    CatalogStageView,
    LayerLabel,
    PartRule,
)
from services import catalog_media_service as media

logger = logging.getLogger(__name__)

# The longest name on a table (concept §4) and the longest layer label.
NAME_MAX = 60
LABEL_MAX = 40

# A plant's dictionary and a card's rules are tens of rows; this is the
# ceiling a read never passes, whatever a script wrote.
MAX_RULES = 5_000
LIST_LIMIT_DEFAULT = 200
LIST_LIMIT_MAX = 1_000

# The four letters Russian has and Ukrainian does not. A name with one is a
# name typed on the wrong keyboard layout, and it would go onto every table.
RUSSIAN_LETTERS = "ыэёъ"

LAYER_CODES = tuple(layer.code for layer in battery_layers.LAYERS)

# The marks of the tuning tree (concept §2), from where the classifier placed
# a group.
MARK_UNNAMED = "unnamed"
MARK_UNRECOGNISED = "unrecognised"
MARK_GUESSED = "guessed"

NOT_A_BATTERY = "Назви й шари деталей налаштовують лише для моделі батареї"
NO_MODEL = "3D-модель не знайдено"
NO_SUCH_PART = "Такої деталі в цій моделі немає - оновіть сторінку"
NOTHING_TO_SAY = "Правило нічого не змінює - оберіть шар або напишіть назву"
RACED = "Цю деталь щойно змінив хтось інший - оновіть сторінку"
OTHER_FILE = "Правило на одну деталь зроблено для іншого файлу моделі - оновіть сторінку"
NO_RULE = "Правило не знайдено - оновіть сторінку"
ALREADY_RETIRED = "Правило вже знято"
EMPTY_NAME = "Назва порожня - напишіть, що це за деталь"
EMPTY_LABEL = "Підпис порожній - напишіть, як називати шар"
# «Р-25g-b»: the tuning screen of a processed model whose job is gone or not
# ready (queued again, failed, confirmed from another tab, deleted).
NO_PENDING = "Обробленої моделі немає - оновіть сторінку"

SUBJECTS = ("live", "pending")


# --- the words -------------------------------------------------------------


def russian_letter(text: str) -> str | None:
    """The first Russian-only letter in the text, lower-cased, or None."""
    for char in text:
        if char.lower() in RUSSIAN_LETTERS:
            return char.lower()
    return None


def clean_name(raw: str | None) -> str:
    """A part's name as typed, trimmed, or the Ukrainian sentence that refuses it (§4)."""
    text = (raw or "").strip()
    if not text:
        raise ValidationError(EMPTY_NAME)
    letter = russian_letter(text)
    if letter is not None:
        raise ValidationError(f"Назва містить російську літеру «{letter}» - напишіть українською")
    if len(text) > NAME_MAX:
        raise ValidationError(f"Назва довша за {NAME_MAX} символів ({len(text)}) - скоротіть її")
    return text


def clean_label(raw: str | None) -> str:
    """A layer's label as typed, trimmed, or its refusal."""
    text = (raw or "").strip()
    if not text:
        raise ValidationError(EMPTY_LABEL)
    letter = russian_letter(text)
    if letter is not None:
        raise ValidationError(f"Підпис містить російську літеру «{letter}» - напишіть українською")
    if len(text) > LABEL_MAX:
        raise ValidationError(
            f"Підпис довший за {LABEL_MAX} символів ({len(text)}) - скоротіть його"
        )
    return text


def changes_word(count: int) -> str:
    return f"{count} {plural(count, 'зміна', 'зміни', 'змін')}"


def _guess_word(key: str) -> str | None:
    """The family word that placed this normalised name — what the amber mark quotes."""
    for _code, words in battery_layers.FAMILY_RULES:
        for word in words:
            if word in key:
                return word
    return None


# --- loading what the stamp reads ---------------------------------------------


def _row(rule: PartRule) -> battery_layers.RuleRow:
    return battery_layers.RuleRow(
        scope=rule.scope,
        match_kind=rule.match_kind,
        match_key=rule.match_key,
        layer_code=rule.layer_code,
        name_uk=rule.name_uk,
        media_sha=rule.media_sha,
    )


async def _rules(db: AsyncSession, battery_id: int, *, with_drafts: bool) -> list[PartRule]:
    """The card's and the plant's rules not retired; drafts after live, so a draft wins.

    A plant draft made from another card's screen is a draft of THAT card's
    publish — `from_rows` applies it here only if this model has the part it
    names, which is the same test `publish` uses to make it live.
    """
    states = ("live", "draft") if with_drafts else ("live",)
    stmt = (
        select(PartRule)
        .where(
            PartRule.retired_at.is_(None),
            PartRule.state.in_(states),
            or_(
                PartRule.scope == "plant",
                and_(PartRule.scope == "card", PartRule.battery_id == battery_id),
            ),
        )
        .order_by(PartRule.state.desc(), PartRule.id)
        .limit(MAX_RULES)
    )
    # `desc()` on the state puts 'live' before 'draft'.
    return list((await db.scalars(stmt)).all())


async def load_labels(db: AsyncSession) -> dict[str, str]:
    rows = (await db.execute(select(LayerLabel.code, LayerLabel.label_uk))).tuples().all()
    return dict(rows)


async def load_views(db: AsyncSession, battery_id: int) -> dict[str, dict[str, str]]:
    rows = (
        await db.execute(
            select(CatalogStageView.stage, CatalogStageView.layers).where(
                CatalogStageView.battery_id == battery_id
            )
        )
    ).all()
    return {stage: dict(layers or {}) for stage, layers in rows}


async def stamp_inputs(
    db: AsyncSession, owner_kind: str, owner_id: int, *, with_drafts: bool = False
) -> media.StampInputs | None:
    """The rules, labels and stage views live now — None for a cell or a material.

    The upload door, the worker and «Підтвердити» call this at the moment they
    stamp, so a model is always stamped with the rules of that moment (§6).
    """
    if owner_kind != "battery":
        return None
    rules = await _rules(db, owner_id, with_drafts=with_drafts)
    return media.StampInputs(
        rows=tuple(_row(rule) for rule in rules),
        labels=await load_labels(db),
        views=await load_views(db, owner_id),
    )


# --- the live model ---------------------------------------------------------


async def _live_or_none(
    db: AsyncSession, battery_id: int, *, lock: bool = False
) -> CatalogMedia | None:
    stmt = select(CatalogMedia).where(
        CatalogMedia.battery_id == battery_id, CatalogMedia.kind == "model3d"
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def _live(db: AsyncSession, battery_id: int, *, lock: bool = False) -> CatalogMedia:
    row = await _live_or_none(db, battery_id, lock=lock)
    if row is None:
        raise NotFoundError(NO_MODEL)
    return row


@dataclass(frozen=True)
class PendingFile:
    """A card's READY job, handed in by `model_jobs` («Р-25g-b»).

    `model_jobs` imports this module, so the job is loaded there and passed
    here as bytes and facts — this module never reads `catalog_media_jobs`.
    The content is the worker's gzip; a model processed before «Р-25g-a» (the
    plant's `6S3P_EVE50E.glb`) carries `extras.layer` and no `part` / `pid`,
    and needs none: the classifier works from the CAD names in the file.
    """

    job_id: int
    content: bytes
    sha256: str
    original_name: str
    size_out: int | None
    finished_at: datetime | None
    uploaded_by_name: str

    @property
    def v(self) -> str:
        # The value `model_jobs.job_view` gives the panel as `v`.
        return self.sha256[:16]

    def view(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "v": self.v,
            "original_name": self.original_name,
            "size_out": self.size_out,
            "finished_at": _iso(self.finished_at),
            "uploaded_by_name": self.uploaded_by_name,
        }


# The worker stores every result gzipped (`prepare_model`, `mtime=0`).
PENDING_ENCODING = "gzip"


def require_battery(owner_kind: str) -> None:
    if owner_kind != "battery":
        raise ValidationError(NOT_A_BATTERY)


@dataclass(frozen=True)
class _Reading:
    """One saved model classified twice: with the live rules and with the drafts."""

    geometry_sha: str
    live: battery_layers.Classification
    drafted: battery_layers.Classification
    mesh_nodes: frozenset[int]
    #: The stage views the file carries in its root extras («Р-25g-c»), None without.
    views_on_file: dict[str, dict[str, str]] | None = None


def _read(content: bytes, encoding: str, live: list[Any], drafted: list[Any]) -> _Reading:
    glb = media.read_stored(content, encoding)
    geometry = media.geometry_sha(glb)
    root = glb.gltf.get("extras")
    return _Reading(
        views_on_file=stage_views.clean_on_file(
            root.get("stage_views") if isinstance(root, dict) else None
        ),
        geometry_sha=geometry,
        live=battery_layers.classify(
            glb.gltf, battery_layers.PartRules.from_rows(live, geometry_sha=geometry)
        ),
        drafted=battery_layers.classify(
            glb.gltf, battery_layers.PartRules.from_rows(drafted, geometry_sha=geometry)
        ),
        mesh_nodes=frozenset(mesh_node_indices(glb.gltf)),
    )


def _name(
    classification: battery_layers.Classification, pid: int, labels: Mapping[str, str]
) -> str:
    return classification.names.get(pid) or media.label_of(classification.assignments[pid], labels)


def _mark(classification: battery_layers.Classification, pid: int) -> str | None:
    source = classification.sources.get(pid)
    nameless = classification.parts.get(pid, "").startswith(battery_layers.PART_NAMELESS)
    if source == battery_layers.SOURCE_OTHER:
        if nameless and pid not in classification.names:
            return MARK_UNNAMED
        return MARK_UNRECOGNISED
    if source == battery_layers.SOURCE_FAMILY:
        return MARK_GUESSED
    return None


# «Р-25h» — why a part is in its layer, as the one-part editor says it: the
# kind, and the name it rests on for a part above or a material.
REASON_RULE = "rule"
REASON_NAME = "name"
REASON_ANCESTOR = "ancestor"
REASON_MATERIAL = "material"
REASON_OTHER = "other"

_REASON_OF_SOURCE = {
    battery_layers.SOURCE_RULE: REASON_RULE,
    battery_layers.SOURCE_TABLE: REASON_NAME,
    battery_layers.SOURCE_FAMILY: REASON_NAME,
    battery_layers.SOURCE_ANCESTOR: REASON_ANCESTOR,
    battery_layers.SOURCE_MATERIAL: REASON_MATERIAL,
    battery_layers.SOURCE_OTHER: REASON_OTHER,
}


def _reason(classification: battery_layers.Classification, pid: int) -> dict[str, Any]:
    """One part's reason: `{pid, kind, name}` — `name` only for a part above or a material."""
    kind = _REASON_OF_SOURCE.get(classification.sources.get(pid, ""), REASON_OTHER)
    name = classification.reasons.get(pid) if kind in (REASON_ANCESTOR, REASON_MATERIAL) else None
    return {"pid": pid, "kind": kind, "name": name}


def _match_of(part: str) -> tuple[str, str]:
    """The rule that names a whole group: by name for a named one, by appearance otherwise."""
    if part.startswith(battery_layers.PART_NAMED):
        return "name", part[len(battery_layers.PART_NAMED) :]
    return "appearance", part[len(battery_layers.PART_NAMELESS) :]


def _value(
    classification: battery_layers.Classification, pid: int, labels: Mapping[str, str]
) -> tuple[str, str]:
    """One part's (layer, name on the tables) under a classification."""
    return classification.assignments[pid], _name(classification, pid, labels)


def _row_value(
    classification: battery_layers.Classification, pids: list[int], labels: Mapping[str, str]
) -> tuple[tuple[str, str], int]:
    """The value most of a group's parts share — a tie is the lowest pid's — and its first pid.

    A group is uniform unless a rule names one node of it, so this is almost
    always the first part's value; the majority keeps one renamed part of
    eight from renaming the row.
    """
    counts: dict[tuple[str, str], int] = {}
    first: dict[tuple[str, str], int] = {}
    for pid in pids:
        value = _value(classification, pid, labels)
        counts[value] = counts.get(value, 0) + 1
        first.setdefault(value, pid)
    best = max(counts, key=lambda value: (counts[value], -first[value]))
    return best, first[best]


def _side_of(layer: str, name: str, labels: Mapping[str, str]) -> dict[str, Any]:
    return {"layer": layer, "layer_label": media.label_of(layer, labels), "name_uk": name}


def _groups(
    live: battery_layers.Classification,
    drafted: battery_layers.Classification,
    labels: Mapping[str, str],
) -> list[dict[str, Any]]:
    """The tree's rows as they will be once the drafts are live («Р-25g-b»).

    One row per group key, in the viewer's layer order, then by CAD name. The
    row carries the drafted reading — what the person is building, and what
    the screen paints part by part, so the browser holds no rule logic. A row
    that differs from what is live is `draft`, with the live values in `was`;
    `members` lists only the parts whose own values differ from the row's (a
    rule on one node), and is empty for almost every group. The group key does
    not depend on the rules, so both readings group the parts alike.
    """
    pids: dict[str, list[int]] = {}
    for pid in sorted(drafted.assignments):
        pids.setdefault(drafted.parts[pid], []).append(pid)
    order = {code: position for position, code in enumerate(LAYER_CODES)}
    groups: list[dict[str, Any]] = []
    for part, members in pids.items():
        (layer, name), shown_by = _row_value(drafted, members, labels)
        live_value, _ = _row_value(live, members, labels)
        draft = (layer, name) != live_value
        match_kind, match_key = _match_of(part)
        mark = _mark(drafted, shown_by)
        odd: list[dict[str, Any]] = []
        for pid in members:
            value = _value(drafted, pid, labels)
            if value == (layer, name):
                continue
            odd.append(
                {
                    "pid": pid,
                    **_side_of(*value, labels),
                    "draft": value != _value(live, pid, labels),
                }
            )
        groups.append(
            {
                "part": part,
                "cad_name": drafted.part_names.get(part, ""),
                "count": len(members),
                "pids": members,
                "layer": layer,
                "layer_label": media.label_of(layer, labels),
                "name_uk": name,
                "mark": mark,
                "guessed_word": _guess_word(match_key) if mark == MARK_GUESSED else None,
                "match_kind": match_kind,
                "match_key": match_key,
                "draft": draft,
                "was": _side_of(*live_value, labels) if draft else None,
                "members": odd,
                # «Р-25h»: per part, in `pids` order, why it is in its layer
                # under the drafted reading — what the one-part editor says.
                "reasons": [_reason(drafted, pid) for pid in members],
            }
        )
    groups.sort(key=lambda group: (order.get(group["layer"], 99), group["cad_name"].lower()))
    return groups


def _targets(
    rule: PartRule | battery_layers.RuleRow,
    classification: battery_layers.Classification,
    mesh_nodes: frozenset[int],
) -> list[int]:
    """The mesh nodes of this model a rule speaks about."""
    key = rule.match_key.strip()
    if rule.match_kind == "node":
        return [int(key)] if key.isdecimal() and int(key) in mesh_nodes else []
    if rule.match_kind == "name":
        part = battery_layers.PART_NAMED + battery_layers.normalise(key)
    else:
        part = battery_layers.PART_NAMELESS + key
    return sorted(pid for pid, value in classification.parts.items() if value == part)


def _relevant_drafts(
    rules: Iterable[PartRule], battery_id: int, reading: _Reading
) -> list[PartRule]:
    """The drafts this card's publish makes live: its own, and the plant's it has the part for."""
    chosen: list[PartRule] = []
    for rule in rules:
        if rule.state != "draft":
            continue
        own = rule.scope == "card" and rule.battery_id == battery_id
        if own or (rule.scope == "plant" and _targets(rule, reading.live, reading.mesh_nodes)):
            chosen.append(rule)
    return chosen


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def rule_view(rule: PartRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "scope": rule.scope,
        "battery_id": rule.battery_id,
        "match_kind": rule.match_kind,
        "match_key": rule.match_key,
        "media_sha": rule.media_sha,
        "layer_code": rule.layer_code,
        "name_uk": rule.name_uk,
        "state": rule.state,
        "created_by_name": rule.created_by_name,
        "created_at": _iso(rule.created_at),
        "retired_at": _iso(rule.retired_at),
        "retired_by_name": rule.retired_by_name,
    }


def _side(
    classification: battery_layers.Classification, pids: list[int], labels: Mapping[str, str]
) -> dict[str, Any]:
    first = pids[0]
    layer = classification.assignments[first]
    return {
        "layer": layer,
        "layer_label": media.label_of(layer, labels),
        "name_uk": _name(classification, first, labels),
    }


# --- the tuning state -------------------------------------------------------


def _subject_file(row: CatalogMedia | None, pending: PendingFile | None) -> tuple[bytes, str]:
    """The bytes the screen tunes: the pending job's when given, else the confirmed file's."""
    if pending is not None:
        return pending.content, PENDING_ENCODING
    if row is None:
        raise NotFoundError(NO_MODEL)
    return row.content, row.content_encoding


def _live_view(row: CatalogMedia) -> dict[str, Any]:
    return {
        "sha": row.sha256,
        "v": row.sha256[:16],
        "confirmed_at": _iso(row.confirmed_at),
        "confirmed_by_name": row.confirmed_by_name,
        "updated_at": _iso(row.updated_at),
    }


async def tuning_state(
    db: AsyncSession, battery_id: int, *, pending: PendingFile | None = None
) -> dict[str, Any]:
    """What the tuning screen draws: the version, the drafted groups, the drafts and their diffs.

    Two subjects («Р-25g-b»): the confirmed file (`pending=None`, the subject
    «live»), or the card's ready job before «Підтвердити» (`pending` — the
    route loads it through `model_jobs`). The same classification runs over
    either file; for a pending one `live` is the confirmed model's block, or
    None on a card that has none yet, and `stale` is always False — the
    confirm stamps the job afresh anyway.
    """
    await media._require_owner(db, "battery", battery_id)
    row = await _live_or_none(db, battery_id)
    content, encoding = _subject_file(row, pending)
    rules = await _rules(db, battery_id, with_drafts=True)
    labels = await load_labels(db)
    views = await load_views(db, battery_id)
    live_rows = [_row(rule) for rule in rules if rule.state == "live"]
    all_rows = [_row(rule) for rule in rules]
    on_the_tables = row if pending is None else None

    def compute() -> tuple[_Reading, str | None]:
        reading = _read(content, encoding, live_rows, all_rows)
        if on_the_tables is None:
            return reading, None
        # Whether the file on the tables carries what is live now — an old file
        # without `part` / `pid`, a live rule retired, a label renamed.
        fresh = media.restamp(
            on_the_tables.content,
            inputs=media.StampInputs(rows=tuple(live_rows), labels=labels, views=views),
            encoding=on_the_tables.content_encoding,
            pack=False,
        )
        return reading, fresh.sha256

    reading, live_sha = await asyncio.to_thread(compute)
    drafts = _relevant_drafts(rules, battery_id, reading)
    draft_views: list[dict[str, Any]] = []
    for rule in drafts:
        view = rule_view(rule)
        pids = _targets(rule, reading.drafted, reading.mesh_nodes)
        if pids:
            part = reading.live.parts[pids[0]]
            view["diff"] = {
                "part": part,
                "cad_name": reading.live.part_names.get(part, ""),
                "count": len(pids),
                "pids": pids,
                "before": _side(reading.live, pids, labels),
                "after": _side(reading.drafted, pids, labels),
            }
        else:
            view["diff"] = None
        draft_views.append(view)

    return {
        "subject": "pending" if pending is not None else "live",
        "pending": pending.view() if pending is not None else None,
        "live": _live_view(row) if row is not None else None,
        "base_v": pending.v if pending is not None else (row.sha256[:16] if row else None),
        "geometry_sha": reading.geometry_sha,
        # True when a publish with no drafts would still write a new file.
        "stale": row is not None and live_sha is not None and live_sha != row.sha256,
        "groups": _groups(reading.live, reading.drafted, labels),
        "drafts": draft_views,
        "draft_count": len(draft_views),
        "layers": [
            {"code": code, "label_uk": media.label_of(code, labels)} for code in LAYER_CODES
        ],
        "stage_views": stage_views_block(views, reading.views_on_file),
    }


# --- the stage views («Р-25g-c») ----------------------------------------------


def stage_views_block(
    saved: Mapping[str, Mapping[str, str]], on_file: dict[str, dict[str, str]] | None
) -> dict[str, Any]:
    """What the screen's stage row needs: the defaults, the card's differences, the result.

    `on_file` is what the tuned file carries — None for a file stamped before
    «Р-25g-c», which the station shows as the whole product. A saved view
    reaches the tables with the next publish or confirm, like every draft.
    """
    return {
        "stages": [
            {"code": stage, "label_uk": stage_views.STAGE_LABELS[stage]}
            for stage in stage_views.STAGES
        ],
        "states": list(stage_views.STATES),
        "defaults": {stage: dict(view) for stage, view in stage_views.DEFAULTS.items()},
        "saved": {stage: dict(saved.get(stage) or {}) for stage in stage_views.STAGES},
        "effective": stage_views.effective(saved),
        "on_file": on_file,
    }


def _stage_label(stage: str) -> str:
    return stage_views.STAGE_LABELS[stage]


def _full_view(layers: Mapping[str, Any], labels: Mapping[str, str]) -> dict[str, str]:
    """A view as sent: all nine codes, each one of the three states — or the sentence that refuses it."""
    for code in layers:
        if code not in LAYER_CODES:
            raise ValidationError(f"Такого шару немає: «{code}» - оберіть один із дев'яти")
    missing = [media.label_of(code, labels) for code in LAYER_CODES if code not in layers]
    if missing:
        names = ", ".join(f"«{name}»" for name in missing)
        raise ValidationError(f"Вигляд має назвати всі дев'ять шарів - бракує: {names}")
    view: dict[str, str] = {}
    for code in LAYER_CODES:
        state = layers[code]
        if state not in stage_views.STATES:
            raise ValidationError(
                f"Шар «{media.label_of(code, labels)}» може бути лише показано, фоном або сховано"
            )
        view[code] = state
    return view


async def put_stage_view(
    db: AsyncSession,
    battery_id: int,
    stage: str,
    layers: Mapping[str, Any],
    *,
    actor_name: str,
) -> dict[str, Any]:
    """Save one stage's view of this card's model — only its difference from the default.

    Saving the default view stores `{}`; there is no delete. Nothing changed
    (the effective view is the one already in force) writes no row and no
    journal line. Otherwise one «Каталог» line names each layer that moved,
    «було → стало». The file is not touched here: the view reaches the
    tables with the next «Показувати на столах» or confirm.
    """
    owner_name = await media._require_owner(db, "battery", battery_id)
    if stage not in stage_views.STAGES:
        known = ", ".join(stage_views.STAGE_LABELS[code] for code in stage_views.STAGES)
        raise ValidationError(f"Такого етапу немає: «{stage}» - вигляд буває для етапів {known}")
    labels = await load_labels(db)
    view = _full_view(layers, labels)
    saved = await load_views(db, battery_id)
    before = stage_views.effective_view(stage, saved.get(stage))
    sparse = stage_views.difference(stage, view)
    changed = stage_views.changed_layers(before, view)
    if changed:
        await db.execute(
            pg_insert(CatalogStageView)
            .values(battery_id=battery_id, stage=stage, layers=sparse, updated_by_name=actor_name)
            .on_conflict_do_update(
                index_elements=["battery_id", "stage"],
                set_={"layers": sparse, "updated_by_name": actor_name, "updated_at": func.now()},
            )
        )
        words = "; ".join(
            f"{media.label_of(code, labels)} {stage_views.STATE_WORDS[was]} → "
            f"{stage_views.STATE_WORDS[now]}"
            for code, was, now in changed
        )
        _journal(db, actor_name, f"{owner_name}: вигляд «{_stage_label(stage)}»: {words}")
        await db.commit()
    return {
        "stage": stage,
        "changed": bool(changed),
        "saved": sparse if changed else dict(saved.get(stage) or {}),
        "effective": view,
    }


# --- writing a rule ---------------------------------------------------------


@dataclass(frozen=True)
class RuleInput:
    match_kind: str
    match_key: str
    media_sha: str | None = None
    layer_code: str | None = None
    name_uk: str | None = None
    card_only: bool = False


def _scope(payload: RuleInput) -> str:
    # q1 a: a name rule is the plant's unless narrowed; the CAD look and one
    # node are only ever this card's.
    if payload.match_kind == "name" and not payload.card_only:
        return "plant"
    return "card"


def _journal(db: AsyncSession, actor: str, description: str) -> None:
    db.add(AdminActionLog(admin_name=actor, action_type="Каталог", description=description))


def _what(owner_name: str, cad_name: str, count: int) -> str:
    return f"{owner_name}, деталь «{cad_name}» ×{count}"


async def put_rule(
    db: AsyncSession,
    battery_id: int,
    payload: RuleInput,
    *,
    actor_name: str,
    pending: PendingFile | None = None,
) -> dict[str, Any]:
    """Create or replace one draft rule; the old draft for the same key is retired.

    The part must exist in the file being tuned — the confirmed one, or the
    ready job's (`pending`, «Р-25g-b») — and a node rule is pinned to that
    file's geometry. The draft itself belongs to the card, not to a file: the
    row written while tuning the pending model is the one a later publish of
    the confirmed model picks up.
    """
    owner_name = await media._require_owner(db, "battery", battery_id)
    if payload.match_kind not in battery_layers.RULE_MATCH_KINDS:
        raise ValidationError("Правило шукає деталь за назвою, за виглядом або за однією деталлю")
    layer = payload.layer_code
    if layer is not None and layer not in LAYER_CODES:
        raise ValidationError(f"Такого шару немає: «{layer}» - оберіть один із дев'яти")
    name = clean_name(payload.name_uk) if payload.name_uk is not None else None
    if layer is None and name is None:
        raise ValidationError(NOTHING_TO_SAY)

    raw_key = (payload.match_key or "").strip()
    if payload.match_kind == "name":
        key = battery_layers.normalise(raw_key)
    elif payload.match_kind == "node":
        if not raw_key.isdecimal():
            raise ValidationError(NO_SUCH_PART)
        key = str(int(raw_key))
    else:
        key = raw_key
    if not key:
        raise ValidationError(NO_SUCH_PART)
    scope = _scope(payload)
    media_sha = (payload.media_sha or "").strip().lower() or None
    if payload.match_kind != "node":
        media_sha = None

    content, encoding = _subject_file(
        await _live_or_none(db, battery_id) if pending is None else None, pending
    )
    rules = await _rules(db, battery_id, with_drafts=True)
    labels = await load_labels(db)
    candidate = battery_layers.RuleRow(
        scope=scope,
        match_kind=payload.match_kind,
        match_key=key,
        layer_code=layer,
        name_uk=name,
        media_sha=media_sha,
    )
    before_rows = [_row(rule) for rule in rules]
    after_rows = [*before_rows, candidate]
    reading = await asyncio.to_thread(_read, content, encoding, before_rows, after_rows)
    if payload.match_kind == "node" and media_sha != reading.geometry_sha:
        raise ConflictError(OTHER_FILE)
    pids = _targets(candidate, reading.drafted, reading.mesh_nodes)
    if not pids:
        raise ValidationError(NO_SUCH_PART)
    part = reading.drafted.parts[pids[0]]

    if name is not None:
        # §4 ★: one name, one group, inside one model, case-insensitively.
        # Compared with the names people GAVE the other groups — two groups
        # that both show their layer's label are not a duplicate anybody typed.
        folded = name.casefold()
        for pid, other in reading.drafted.names.items():
            if reading.drafted.parts.get(pid) == part or other.casefold() != folded:
                continue
            layer_label = media.label_of(reading.drafted.assignments[pid], labels)
            raise ValidationError(
                f"Назва «{other}» вже є у цій моделі (шар «{layer_label}»). "
                "Оберіть іншу - або перенесіть деталь у ту саму групу"
            )

    identity = (
        PartRule.scope == scope,
        PartRule.battery_id.is_(None) if scope == "plant" else PartRule.battery_id == battery_id,
        PartRule.match_kind == payload.match_kind,
        PartRule.match_key == key,
        PartRule.state == "draft",
        PartRule.retired_at.is_(None),
    )
    await db.execute(
        update(PartRule)
        .where(*identity)
        .values(retired_at=func.now(), retired_by_name=actor_name)
        .execution_options(synchronize_session=False)
    )
    inserted = (
        await db.execute(
            pg_insert(PartRule)
            .values(
                scope=scope,
                battery_id=None if scope == "plant" else battery_id,
                match_kind=payload.match_kind,
                match_key=key,
                media_sha=media_sha,
                layer_code=layer,
                name_uk=name,
                state="draft",
                created_by_name=actor_name,
            )
            .on_conflict_do_nothing(
                index_elements=["scope", "battery_id", "match_kind", "match_key", "state"],
                index_where=PartRule.retired_at.is_(None),
            )
            .returning(PartRule.id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        raise ConflictError(RACED)

    cad_name = reading.drafted.part_names.get(part, "")
    if payload.match_kind == "node":
        cad_name = f"{cad_name}, деталь №{key}"
    what = _what(owner_name, cad_name, len(pids))
    where = " - для всього заводу" if scope == "plant" else ""
    before = _side(reading.live, pids, labels)
    after = _side(reading.drafted, pids, labels)
    if name is not None:
        _journal(
            db, actor_name, f"{what}: назва «{before['name_uk']}» → «{after['name_uk']}»{where}"
        )
    if layer is not None:
        _journal(
            db,
            actor_name,
            f"{what}: шар «{before['layer_label']}» → «{after['layer_label']}»{where}",
        )
    await db.commit()
    created = await db.get(PartRule, inserted)
    if created is None:  # retired by somebody between the commit and this read
        raise NotFoundError(NO_RULE)
    return rule_view(created)


async def _retire(db: AsyncSession, rule: PartRule, actor_name: str) -> None:
    if rule.retired_at is not None:
        raise ConflictError(ALREADY_RETIRED)
    result = await db.execute(
        update(PartRule)
        .where(PartRule.id == rule.id, PartRule.retired_at.is_(None))
        .values(retired_at=func.now(), retired_by_name=actor_name)
        .execution_options(synchronize_session=False)
    )
    if not getattr(result, "rowcount", 0):
        raise ConflictError(ALREADY_RETIRED)


def _says(rule: PartRule, labels: Mapping[str, str]) -> str:
    parts = []
    if rule.name_uk is not None:
        parts.append(f"назва «{rule.name_uk}»")
    if rule.layer_code is not None:
        parts.append(f"шар «{media.label_of(rule.layer_code, labels)}»")
    return ", ".join(parts)


async def retire_card_rule(
    db: AsyncSession, battery_id: int, rule_id: int, *, actor_name: str
) -> dict[str, Any]:
    """Withdraw a rule from the tuning screen: this card's, or a plant rule this model has."""
    owner_name = await media._require_owner(db, "battery", battery_id)
    rule = await db.get(PartRule, rule_id)
    if rule is None or (rule.scope == "card" and rule.battery_id != battery_id):
        raise NotFoundError(NO_RULE)
    labels = await load_labels(db)
    await _retire(db, rule, actor_name)
    word = "чернетку" if rule.state == "draft" else "правило"
    where = " - для всього заводу" if rule.scope == "plant" else ""
    _journal(
        db,
        actor_name,
        f"{owner_name}, деталь «{rule.match_key}»: {word} знято ({_says(rule, labels)}){where}",
    )
    await db.commit()
    await db.refresh(rule)
    return rule_view(rule)


# --- the publish ------------------------------------------------------------


def stale_sentence(row: CatalogMedia) -> str:
    """The 409 of a publish over a version somebody else changed (§6)."""
    report = row.report or {}
    if report.get("published_sha") == row.sha256 and report.get("published_by_name"):
        who = str(report["published_by_name"])
    else:
        who = row.confirmed_by_name or row.uploaded_by_name
    at = to_kyiv(row.updated_at).strftime("%H:%M")
    return (
        f"Модель змінили, поки ви налаштовували ({who} о {at}). "
        "Оновіть сторінку - ваші чернетки збережено"
    )


def shown_on_the_tables(owner_name: str, count: int) -> str:
    """The journal line of drafts going live — the publish's and the confirm's."""
    return f"{owner_name}: показано на столах: {changes_word(count)}"


async def make_drafts_live(
    db: AsyncSession, battery_id: int, content: bytes, encoding: str, *, actor_name: str
) -> int:
    """The card's relevant drafts go live against this file; how many — not committed.

    The one flip both «Показувати на столах» and «Підтвердити» with drafts
    («Р-25g-b») run: the card's own drafts, and a plant draft only when this
    file has its part (`_relevant_drafts`). The live rule of the same identity
    is retired and the draft's own row turns live — nothing is deleted. The
    caller restamps with `stamp_inputs` afterwards, in the same transaction.
    """
    rules = await _rules(db, battery_id, with_drafts=True)
    live_rows = [_row(rule) for rule in rules if rule.state == "live"]
    reading = await asyncio.to_thread(_read, content, encoding, live_rows, live_rows)
    drafts = _relevant_drafts(rules, battery_id, reading)
    for draft in drafts:
        await db.execute(
            update(PartRule)
            .where(
                PartRule.scope == draft.scope,
                PartRule.battery_id.is_(None)
                if draft.battery_id is None
                else PartRule.battery_id == draft.battery_id,
                PartRule.match_kind == draft.match_kind,
                PartRule.match_key == draft.match_key,
                PartRule.state == "live",
                PartRule.retired_at.is_(None),
            )
            .values(retired_at=func.now(), retired_by_name=actor_name)
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(PartRule)
            .where(PartRule.id == draft.id)
            .values(state="live")
            .execution_options(synchronize_session=False)
        )
    return len(drafts)


async def _restamp_in_force(
    db: AsyncSession, row: CatalogMedia, *, actor_name: str, published: int
) -> tuple[media.Restamped, bool, bool]:
    """Rewrite the confirmed file with the rules in force now — not committed.

    The one restamp «Показувати на столах» and «Оновити» of «Назви деталей»
    («Р-25g-d») both run, after any drafts were flipped: the live rules, the
    plant's labels and the card's stage views, never a draft. A new version
    only when the sha moved; the snapshot (`thumb`) is cleared only when the
    membership of «Інше» changed, because that is the only change a snapshot
    shows. Answers the restamp, whether it changed, whether the thumb reset.
    """
    if row.battery_id is None:  # a battery's row by the caller's lookup
        raise ValidationError(NOT_A_BATTERY)
    inputs = await stamp_inputs(db, "battery", row.battery_id)
    if inputs is None:  # unreachable for a battery; the type says it may be
        raise ValidationError(NOT_A_BATTERY)
    restamped = await media.restamp_async(row.content, inputs=inputs, encoding=row.content_encoding)
    changed = restamped.sha256 != row.sha256
    thumb_reset = changed and restamped.other_before != restamped.other_after
    if changed:
        values: dict[str, Any] = {
            "content": restamped.content,
            "byte_size": restamped.byte_size,
            "sha256": restamped.sha256,
            "layers": {"layers": restamped.layers},
            "report": {
                **(row.report or {}),
                "published_by_name": actor_name,
                "published_sha": restamped.sha256,
                "published_changes": published,
            },
        }
        if thumb_reset:
            # §6: the snapshot shows which parts are grey; a name alone keeps it.
            values["thumb"] = None
            values["thumb_sha256"] = None
        await db.execute(
            update(CatalogMedia)
            .where(CatalogMedia.id == row.id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
    return restamped, changed, thumb_reset


async def _locked_live(db: AsyncSession, battery_id: int, base_v: str) -> CatalogMedia:
    """The confirmed row, locked — 409 with who and when if `base_v` is not its version."""
    row = await _live(db, battery_id, lock=True)
    if (base_v or "").strip().lower() != row.sha256[:16]:
        raise ConflictError(stale_sentence(row))
    return row


async def publish(
    db: AsyncSession, battery_id: int, *, base_v: str, actor_name: str
) -> dict[str, Any]:
    """Make the drafts live and rewrite the saved file once — a new version only if it changed."""
    owner_name = await media._require_owner(db, "battery", battery_id)
    row = await _locked_live(db, battery_id, base_v)

    published = await make_drafts_live(
        db, battery_id, row.content, row.content_encoding, actor_name=actor_name
    )
    restamped, changed, thumb_reset = await _restamp_in_force(
        db, row, actor_name=actor_name, published=published
    )
    if changed or published:
        _journal(db, actor_name, shown_on_the_tables(owner_name, published))
    await db.commit()
    return {
        "v": restamped.sha256[:16],
        "changed": changed,
        "published": published,
        "thumb_reset": thumb_reset,
    }


# --- the models that lag behind the rules («Р-25g-d») --------------------------

# How many confirmed models one read of `lagging_models` restamps at most. The
# plant has a handful; the ceiling keeps a script that stored thousands from
# turning one look at «Система» into minutes of CPU.
LAGGING_EXAMINE_MAX = 200

REFRESHED = "оновлено модель на столах (назви, підписи, вигляди)"


def refreshed_line(owner_name: str) -> str:
    """The journal line of «Оновити» from «Назви деталей»."""
    return f"{owner_name}: {REFRESHED}"


async def lagging_models(db: AsyncSession) -> dict[str, Any]:
    """The confirmed battery models whose restamp with the rules in force gives other bytes.

    A label renamed, a plant rule made live or withdrawn, a default stage view
    changed in code — each leaves files on the tables that say what the rules
    said before. This read finds them without writing: each model is restamped
    in memory (`pack=False`, in a thread) and its digest compared with the one
    stored. A draft never counts — it is not in force. Bounded: the oldest
    `LAGGING_EXAMINE_MAX` models by `updated_at` (a refreshed one moves to the
    back), `cut` when more exist. The answer carries no bytes.
    """
    ids = (
        await db.execute(
            select(CatalogMedia.id, CatalogMedia.battery_id, BatteryConfig.name)
            .join(BatteryConfig, BatteryConfig.id == CatalogMedia.battery_id)
            .where(CatalogMedia.kind == "model3d", CatalogMedia.battery_id.isnot(None))
            .order_by(CatalogMedia.updated_at, CatalogMedia.id)
            .limit(LAGGING_EXAMINE_MAX + 1)
        )
    ).all()
    cut = len(ids) > LAGGING_EXAMINE_MAX
    examined = ids[:LAGGING_EXAMINE_MAX]
    cards: list[dict[str, Any]] = []
    for media_id, battery_id, name in examined:
        # Columns, never the entity: two hundred 16 MB blobs must not pile up
        # in the session's identity map while the loop runs.
        stored = (
            await db.execute(
                select(
                    CatalogMedia.content,
                    CatalogMedia.content_encoding,
                    CatalogMedia.sha256,
                    CatalogMedia.updated_at,
                ).where(CatalogMedia.id == media_id)
            )
        ).one_or_none()
        if stored is None:  # replaced or removed since the id list was read
            continue
        content, encoding, sha, updated_at = stored
        inputs = await stamp_inputs(db, "battery", battery_id)
        if inputs is None:  # unreachable for a battery
            continue
        try:
            fresh = await asyncio.to_thread(
                media.restamp, content, inputs=inputs, encoding=encoding, pack=False
            )
        except ValidationError:
            # A stored file that no longer parses is not «behind the rules»;
            # a refresh could not repair it either. Logged, never counted.
            logger.warning("lagging: the model of battery %s does not parse", battery_id)
            continue
        if fresh.sha256 != sha:
            cards.append(
                {
                    "battery_id": battery_id,
                    "name": name,
                    "v": sha[:16],
                    "updated_at": _iso(updated_at),
                }
            )
    cards.sort(key=lambda card: (str(card["name"]).casefold(), card["battery_id"]))
    return {"count": len(cards), "examined": len(examined), "cut": cut, "cards": cards}


async def refresh(
    db: AsyncSession, battery_id: int, *, base_v: str, actor_name: str
) -> dict[str, Any]:
    """«Оновити» from «Назви деталей»: restamp the confirmed file with the rules in force.

    Never makes a draft live — that stays the tuning screen's
    «Показувати на столах». The 409 of a publish over a changed version, the
    snapshot rule of a publish, the publish's own restamp (`_restamp_in_force`).
    A second call with nothing to change writes nothing and journals nothing.
    """
    owner_name = await media._require_owner(db, "battery", battery_id)
    row = await _locked_live(db, battery_id, base_v)
    restamped, changed, thumb_reset = await _restamp_in_force(
        db, row, actor_name=actor_name, published=0
    )
    if changed:
        _journal(db, actor_name, refreshed_line(owner_name))
    await db.commit()
    return {"v": restamped.sha256[:16], "changed": changed, "thumb_reset": thumb_reset}


# --- the stored models take a new classifier («Р-25h») -------------------------

# Who the journal names for a rewrite nobody pressed.
SYSTEM_ACTOR = "Система"

RECLASSIFIED = "модель на столах переписано за новим порядком шарів"


def reclassified_line(owner_name: str) -> str:
    """The journal line of the start-up rewrite of one model."""
    return f"{owner_name}: {RECLASSIFIED}"


async def restamp_older_classifier(db: AsyncSession) -> list[int]:
    """Rewrite every confirmed battery model whose stamp names an older classifier.

    No path rewrites stored files unattended — «Оновити всі» on «Система» is
    a person's press — so this runs once after the backend starts (`main.py`).
    Each model is its own transaction: the row is taken `FOR UPDATE SKIP
    LOCKED`, so a second process starting at the same moment skips the model
    the first is rewriting and, once that commits, reads the new stamp and
    leaves it. A model whose stamp is current is never rewritten; the rewrite
    is the publish's own (`_restamp_in_force`: the rules in force, never a
    draft; the snapshot reset only when «Інше» moved), off the event loop,
    refused past `MAX_STORED_MODEL_BYTES`. Answers the battery ids rewritten.
    """
    ids = (
        (
            await db.execute(
                select(CatalogMedia.id)
                .where(CatalogMedia.kind == "model3d", CatalogMedia.battery_id.isnot(None))
                .order_by(CatalogMedia.id)
            )
        )
        .scalars()
        .all()
    )
    rewritten: list[int] = []
    for media_id in ids:
        row = (
            await db.execute(
                select(CatalogMedia)
                .where(CatalogMedia.id == media_id)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if row is None or row.battery_id is None:  # gone, or another process holds it
            await db.rollback()
            continue
        battery_id = row.battery_id
        try:
            version = await asyncio.to_thread(
                media.stamped_classifier_of, row.content, row.content_encoding
            )
        except ValidationError:
            logger.warning("reclassify: the model of battery %s does not parse", battery_id)
            await db.rollback()
            continue
        if version >= battery_layers.CLASSIFIER_VERSION:
            await db.rollback()
            continue
        owner_name = await media._require_owner(db, "battery", battery_id)
        restamped, changed, _ = await _restamp_in_force(
            db, row, actor_name=SYSTEM_ACTOR, published=0
        )
        if restamped.byte_size > media.MAX_STORED_MODEL_BYTES:
            logger.warning(
                "reclassify: battery %s would grow to %s bytes, past the stored cap; left as it is",
                battery_id,
                restamped.byte_size,
            )
            await db.rollback()
            continue
        if changed:
            _journal(db, SYSTEM_ACTOR, reclassified_line(owner_name))
            rewritten.append(battery_id)
            logger.info(
                "reclassify: battery %s restamped from classifier %s to %s, v %s",
                battery_id,
                version,
                battery_layers.CLASSIFIER_VERSION,
                restamped.sha256[:16],
            )
        await db.commit()
    return rewritten


# --- the plant's dictionary and the labels ------------------------------------


async def plant_rules(db: AsyncSession, *, limit: int = LIST_LIMIT_DEFAULT) -> list[dict[str, Any]]:
    """The plant's rules, live and retired, newest first — bounded."""
    bounded = max(1, min(limit, LIST_LIMIT_MAX))
    rows = await db.scalars(
        select(PartRule)
        .where(PartRule.scope == "plant")
        .order_by(PartRule.created_at.desc(), PartRule.id.desc())
        .limit(bounded)
    )
    return [rule_view(rule) for rule in rows.all()]


async def retire_plant_rule(db: AsyncSession, rule_id: int, *, actor_name: str) -> dict[str, Any]:
    rule = await db.get(PartRule, rule_id)
    if rule is None or rule.scope != "plant":
        raise NotFoundError(NO_RULE)
    labels = await load_labels(db)
    await _retire(db, rule, actor_name)
    word = "чернетку" if rule.state == "draft" else "правило"
    _journal(
        db,
        actor_name,
        f"Назви деталей: {word} «{rule.match_key}» знято ({_says(rule, labels)})",
    )
    await db.commit()
    await db.refresh(rule)
    return rule_view(rule)


async def layer_labels(db: AsyncSession) -> list[dict[str, Any]]:
    rows = {label.code: label for label in (await db.scalars(select(LayerLabel))).all()}
    answer = []
    for layer in battery_layers.LAYERS:
        stored = rows.get(layer.code)
        answer.append(
            {
                "code": layer.code,
                "label_uk": stored.label_uk if stored is not None else layer.label_uk,
                "default_uk": layer.label_uk,
                "updated_by_name": stored.updated_by_name if stored is not None else None,
                "updated_at": _iso(stored.updated_at) if stored is not None else None,
            }
        )
    return answer


async def set_layer_label(
    db: AsyncSession, code: str, label_uk: str | None, *, actor_name: str
) -> dict[str, Any]:
    if code not in LAYER_CODES:
        raise NotFoundError("Такого шару немає - підписують лише дев'ять шарів")
    # «Повернути типову назву» («Р-25g-d») sends null: the label `LAYERS` carries.
    label = media.label_of(code, {}) if label_uk is None else clean_label(label_uk)
    labels = await load_labels(db)
    before = media.label_of(code, labels)
    if label == before:
        # Nothing to rename: no row touched, no journal line, no model lags.
        return {"code": code, "label_uk": label}
    await db.execute(
        pg_insert(LayerLabel)
        .values(code=code, label_uk=label, updated_by_name=actor_name)
        .on_conflict_do_update(
            index_elements=["code"],
            set_={"label_uk": label, "updated_by_name": actor_name, "updated_at": func.now()},
        )
    )
    back = " (типова назва)" if label_uk is None else ""
    _journal(db, actor_name, f"Підпис шару «{before}» → «{label}»{back}")
    await db.commit()
    return {"code": code, "label_uk": label}
