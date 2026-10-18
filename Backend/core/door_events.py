"""Pure: reading the portal's door events, whatever door they came in by («ХК-6»).

Every name the portal's records and exports are known to use lives in this one
module, in four tables, and every one of them is marked
«за довідником — не підтверджено»: they come from the public-source sketch of 18.10.2026
(`hcc_openapi_sketch_1018.md`), not from the developer guide, which nobody here
has read. Decision D7: the feature is built now on those names as constants in
one place, so when «ХК-2a» reads the guide it changes these tables, not the code.

  * `FIELD_MAP` -- our field → the portal's candidate keys, tried in order.
  * `IMPORT_HEADERS` -- our field → the column headers a portal export prints,
    Ukrainian, Russian and English.
  * `SIGNATURE_HEADER` and its two companions -- the webhook's headers.
  * `IMAGE_FIELDS` -- the keys stripped from a stored payload.

A record this module cannot read is not dropped: `parse_portal_event` answers
None and the caller stores the raw payload as an unparsed event, counted on the
Hik card («подій не розібрано»). No database, no I/O.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")

# ---- «за довідником — не підтверджено» (the sketch, 18.10.2026) -------------
# Our field -> the portal's candidate keys, the first one present wins.
FIELD_MAP: dict[str, tuple[str, ...]] = {
    "event_id": ("eventId",),
    "occurred_at": ("eventTime", "happenTime"),
    "person_id": ("personId",),
    "device_id": ("deviceId",),
    "device_name": ("deviceName",),
    "event_code": ("eventType", "msgType"),
    "direction": ("inAndOutType", "direction"),
    "verify_mode": ("verifyMode", "authType"),
}

# ---- «за довідником — не підтверджено» ---------------------------------------
# Where a pushed or pulled body may hold its list of records; a body with none
# of these is one record itself.
RECORD_LISTS: tuple[str, ...] = ("events", "data", "messages", "records", "list")

# ---- «за довідником — не підтверджено» ---------------------------------------
# A direction code as each candidate key spells it. `direction` 0 entry / 1 exit
# is the remote-control call's (the sketch); `inAndOutType` 1 entry / 0 exit is
# HikCentral's habit. The words are what an export prints.
DIRECTION_CODES: dict[str, dict[str, str]] = {
    "inAndOutType": {"1": "in", "0": "out"},
    "direction": {"0": "in", "1": "out"},
}
DIRECTION_WORDS: dict[str, str] = {
    "in": "in",
    "entry": "in",
    "enter": "in",
    "checkin": "in",
    "check in": "in",
    "вхід": "in",
    "вход": "in",
    "прихід": "in",
    "приход": "in",
    "out": "out",
    "exit": "out",
    "leave": "out",
    "checkout": "out",
    "check out": "out",
    "вихід": "out",
    "выход": "out",
    "ухід": "out",
    "уход": "out",
}

# ---- «за довідником — не підтверджено» ---------------------------------------
# The webhook (the sketch's ClawHub skill): the push carries the signature and
# the timestamp; the verification GET carries the batch id and the timestamp.
#
# The two signatures must never be interchangeable (the «ХК-6» review: a
# handshake that signed two caller-chosen headers with the body's key signed a
# JSON body split at a "."):
#   * the push is HMAC-SHA256(secret, f"{timestamp}.{body}"), its timestamp
#     within TIMESTAMP_SKEW_SECONDS of now, so a captured push cannot be replayed;
#   * the handshake is HMAC-SHA256(VERIFY_KEY, f"{timestamp}.{batch_id}"), where
#     VERIFY_KEY = HMAC-SHA256(secret, VERIFY_KEY_LABEL) -- another key -- and
#     the timestamp is digits and the batch id matches BATCH_ID_PATTERN, so the
#     signed message can never be JSON either.
SIGNATURE_HEADER = "X-Hook-Signature"
TIMESTAMP_HEADER = "X-Hook-Timestamp"
BATCH_HEADER = "X-Hook-Batch-Id"
SIGNATURE_PREFIX = "sha256="
VERIFY_KEY_LABEL = b"verify"
BATCH_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TIMESTAMP_PATTERN = re.compile(r"^[0-9]{1,13}$")
# The hex of an HMAC-SHA256, after an optional `sha256=` prefix.
SIGNATURE_HEX_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
TIMESTAMP_SKEW_SECONDS = 300
# A timestamp past this is milliseconds, not seconds.
MILLISECONDS_FROM = 10**11

# ---- «за довідником — не підтверджено» ---------------------------------------
# Keys whose values are pictures; any other string longer than
# IMAGE_STRING_LIMIT that decodes as base64 is stripped too.
IMAGE_FIELDS: frozenset[str] = frozenset(
    {"picUrl", "faceUrl", "picture", "pictureUrl", "snapPicUrl", "facePicture", "photo"}
)
IMAGE_STRING_LIMIT = 256
# The stored payload's ceiling, as `ck_door_events_payload_size` holds it.
PAYLOAD_LIMIT_BYTES = 4096
STRIPPED = "[зображення прибрано]"

# ---- «за довідником — не підтверджено» (until a sample export, Q7) -----------
# Our field -> the headers a portal export prints, compared after `header_key`.
IMPORT_HEADERS: dict[str, tuple[str, ...]] = {
    "person_id": (
        "ID особи",
        "Ідентифікатор",
        "Ідентифікатор особи",
        "Идентификатор",
        "ID персоны",
        "Person ID",
        "Employee ID",
        "Employee No.",
        "ID",
    ),
    "name": ("ПІБ", "Ім'я", "Ім’я", "Имя", "ФИО", "Name", "Person Name", "Full Name"),
    "occurred_at": (
        "Час події",
        "Дата і час",
        "Время события",
        "Дата и время",
        "Event Time",
        "Time",
        "Authentication Time",
        "Час",
        "Время",
    ),
    "date": ("Дата", "Date"),
    "time_of_day": ("Час доби", "Время суток", "Time of Day"),
    "device_name": (
        "Пристрій",
        "Точка доступу",
        "Устройство",
        "Точка доступа",
        "Device",
        "Device Name",
        "Access Point",
    ),
    "direction": (
        "Напрямок",
        "Вхід/вихід",
        "Направление",
        "Вход/выход",
        "Direction",
        "Attendance Status",
    ),
    "event_code": ("Подія", "Тип події", "Событие", "Тип события", "Event", "Event Type"),
    "verify_mode": (
        "Спосіб перевірки",
        "Способ проверки",
        "Authentication Mode",
        "Verify Mode",
    ),
}

DIRECTIONS = ("in", "out", "unknown")
SOURCES = ("webhook", "poll", "import", "manual")

_BASE64 = re.compile(r"^[A-Za-z0-9+/=\s]+$")


@dataclass(frozen=True)
class ParsedEvent:
    """One record read: what a `door_events` row is made of."""

    occurred_at: datetime
    external_id: str | None = None
    hik_person_id: str | None = None
    device_id: str | None = None
    device_name: str | None = None
    direction: str = "unknown"
    event_code: str | None = None
    verify_mode: str | None = None
    parsed: bool = True
    payload: dict[str, Any] | None = field(default=None, compare=False)


def _first(raw: dict[str, Any], ours: str) -> tuple[str | None, Any]:
    for key in FIELD_MAP[ours]:
        value = raw.get(key)
        if value is not None and value != "":
            return key, value
    return None, None


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def parse_time(value: Any) -> datetime | None:
    """An instant from what a portal or an export writes, always aware.

    ISO with an offset is taken as written; a naive «2026-10-18 07:52:11» (an
    export, or a body without an offset) is Kyiv wall time; ten or thirteen
    digits are epoch seconds or milliseconds. Anything else is None.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=KYIV)
    if isinstance(value, int | float) and not isinstance(value, bool):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.isdigit() and len(text) in (10, 13):
            number = float(text)
        else:
            candidate = text.replace("Z", "+00:00").replace("/", "-")
            try:
                moment = datetime.fromisoformat(candidate)
            except ValueError:
                for pattern in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d-%m-%Y %H:%M:%S"):
                    try:
                        moment = datetime.strptime(text, pattern).replace(tzinfo=KYIV)
                        break
                    except ValueError:
                        continue
                else:
                    return None
            return moment if moment.tzinfo else moment.replace(tzinfo=KYIV)
    if number > 1e12:
        number /= 1000
    if number < 1e9:
        return None
    return datetime.fromtimestamp(number, tz=UTC)


def direction_of(key: str | None, value: Any) -> str:
    """`in`, `out` or `unknown` from a code under its key, or a word."""
    if value is None:
        return "unknown"
    text = str(value).strip().casefold()
    if key is not None and key in DIRECTION_CODES:
        coded = DIRECTION_CODES[key].get(text)
        if coded:
            return coded
    return DIRECTION_WORDS.get(text, "unknown")


def _looks_like_base64(text: str) -> bool:
    if len(text) <= IMAGE_STRING_LIMIT or not _BASE64.match(text):
        return False
    try:
        base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError):
        return False
    return True


def strip_images(value: Any) -> Any:
    """The record with every picture taken out, at any depth."""
    if isinstance(value, dict):
        return {
            key: (STRIPPED if key in IMAGE_FIELDS else strip_images(inner))
            for key, inner in value.items()
        }
    if isinstance(value, list):
        return [strip_images(inner) for inner in value]
    if isinstance(value, str) and _looks_like_base64(value):
        return STRIPPED
    return value


def _size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def bounded_payload(raw: Any) -> dict[str, Any]:
    """What is stored of a record: images stripped, at most 4 KB.

    A record still too large after the strip keeps its short scalar fields
    only, with `_cut: true` -- the facts a person reads, not the bulk.
    """
    stripped = strip_images(raw)
    payload = stripped if isinstance(stripped, dict) else {"value": stripped}
    if _size(payload) <= PAYLOAD_LIMIT_BYTES:
        return payload
    kept: dict[str, Any] = {"_cut": True}
    for key, value in payload.items():
        if isinstance(value, str | int | float | bool) or value is None:
            if isinstance(value, str) and len(value) > IMAGE_STRING_LIMIT:
                continue
            kept[str(key)[:64]] = value
            if _size(kept) > PAYLOAD_LIMIT_BYTES:
                kept.pop(str(key)[:64])
                break
    return kept


def extract_records(body: Any) -> list[Any]:
    """The records in a pushed or pulled body, at whatever depth they sit."""
    if isinstance(body, list):
        records: list[Any] = []
        for item in body:
            records.extend(extract_records(item))
        return records
    if isinstance(body, dict):
        for key in RECORD_LISTS:
            inner = body.get(key)
            if isinstance(inner, list | dict) and inner:
                return extract_records(inner)
        return [body]
    return [body]


def parse_portal_event(raw: Any) -> ParsedEvent | None:
    """One portal record through `FIELD_MAP`, or None when it cannot be read.

    Readable means a dict with a time this module understands; everything else
    on it is optional. None is not «drop it»: the caller stores `unparsed(raw)`.
    """
    if not isinstance(raw, dict):
        return None
    _, when = _first(raw, "occurred_at")
    occurred_at = parse_time(when)
    if occurred_at is None:
        return None
    direction_key, direction_value = _first(raw, "direction")
    return ParsedEvent(
        occurred_at=occurred_at,
        external_id=_text(_first(raw, "event_id")[1], 128),
        hik_person_id=_text(_first(raw, "person_id")[1], 64),
        device_id=_text(_first(raw, "device_id")[1], 64),
        device_name=_text(_first(raw, "device_name")[1], 120),
        direction=direction_of(direction_key, direction_value),
        event_code=_text(_first(raw, "event_code")[1], 16),
        verify_mode=_text(_first(raw, "verify_mode")[1], 16),
        payload=bounded_payload(raw),
    )


def unparsed(raw: Any, received_at: datetime) -> ParsedEvent:
    """A record nobody could read, kept: its arrival as its time, `parsed` false."""
    external = None
    if isinstance(raw, dict):
        external = _text(_first(raw, "event_id")[1], 128)
    return ParsedEvent(
        occurred_at=received_at,
        external_id=external,
        parsed=False,
        payload=bounded_payload(raw),
    )


def import_external_id(person: str | None, occurred_at: datetime, device: str | None) -> str:
    """The natural key of an import row without the portal's event id.

    sha1 of person · instant (UTC, to the second) · device, so the same export
    imported twice is the same rows and adds none.
    """
    moment = occurred_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    basis = f"{(person or '').strip()}·{moment}·{(device or '').strip()}"
    return "sha1:" + hashlib.sha1(basis.encode("utf-8"), usedforsecurity=False).hexdigest()


def sign(secret: str, message: bytes) -> str:
    """HMAC-SHA256 of the message under the secret, as lowercase hex."""
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def timestamp_fresh(value: str | None, now: datetime) -> bool:
    """Digits only, seconds or milliseconds, within the skew of `now`."""
    if not value or not TIMESTAMP_PATTERN.fullmatch(value):
        return False
    number = int(value)
    seconds = number / 1000 if number >= MILLISECONDS_FROM else number
    return abs(now.timestamp() - seconds) <= TIMESTAMP_SKEW_SECONDS


def push_signature(secret: str, timestamp: str, body: bytes) -> str:
    """The push's signature: the timestamp, a dot, the raw body."""
    return sign(secret, timestamp.encode("ascii") + b"." + body)


def signature_ok(
    secret: str, timestamp: str | None, body: bytes, header: str | None, now: datetime
) -> bool:
    """Whether a push is signed for this body at a fresh timestamp; constant time.

    `sha256=<hex>` or the bare hex are both accepted (the sketch is not sure
    which the push sends). A stale or malformed timestamp fails before any
    comparison: it is the replay of a push captured earlier.
    """
    if not secret or not header or timestamp is None or not timestamp_fresh(timestamp, now):
        return False
    given = header.strip()
    if given.lower().startswith(SIGNATURE_PREFIX):
        given = given[len(SIGNATURE_PREFIX) :]
    # `compare_digest` raises TypeError on a non-ASCII str, which was a 500 on a
    # header with a Cyrillic letter (the «ХК-6/7» re-review): the shape first.
    if not SIGNATURE_HEX_PATTERN.fullmatch(given):
        return False
    return hmac.compare_digest(given.lower(), push_signature(secret, timestamp, body))


def verify_key(secret: str) -> bytes:
    """The handshake's own key, derived so it can never sign a push."""
    return hmac.new(secret.encode("utf-8"), VERIFY_KEY_LABEL, hashlib.sha256).digest()


def handshake_ok(timestamp: str | None, batch_id: str | None, now: datetime) -> bool:
    """A handshake pair the GET will answer: a fresh digit timestamp and a plain id."""
    return timestamp_fresh(timestamp, now) and bool(
        batch_id and BATCH_ID_PATTERN.fullmatch(batch_id)
    )


def verification_answer(secret: str, timestamp: str, batch_id: str) -> str:
    """The verification GET's `X-Hook-Signature` value, under the derived key."""
    message = f"{timestamp}.{batch_id}".encode("ascii")
    return SIGNATURE_PREFIX + hmac.new(verify_key(secret), message, hashlib.sha256).hexdigest()


def header_key(header: Any) -> str:
    """A column header as the import compares it: case and spacing folded."""
    return " ".join(str(header).replace("’", "'").split()).casefold()


def import_columns(headers: list[Any]) -> dict[str, int]:
    """Our field -> the column index it is read from, by `IMPORT_HEADERS`."""
    folded = [header_key(h) for h in headers]
    columns: dict[str, int] = {}
    for ours, names in IMPORT_HEADERS.items():
        for name in names:
            key = header_key(name)
            if key in folded and folded.index(key) not in columns.values():
                columns[ours] = folded.index(key)
                break
    return columns
