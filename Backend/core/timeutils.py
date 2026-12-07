"""
The single place time is dealt with.

The container runs in TZ=Europe/Kyiv, and the database columns are timestamptz.
Because of that, a naive datetime.now() compared against timestamptz shifted
query windows by 2-3 hours, and datetime.min next to an aware value crashed
sorted() with a TypeError. All new time arithmetic must go through these.
"""

from datetime import date, datetime, timedelta
from typing import overload
from zoneinfo import ZoneInfo

KYIV_TZ = ZoneInfo("Europe/Kyiv")

# An aware floor for sorting rows that have no submission time.
EPOCH = datetime.min.replace(tzinfo=ZoneInfo("UTC"))


def now_kyiv() -> datetime:
    """The current moment in the plant's timezone."""
    return datetime.now(KYIV_TZ)


def today_kyiv() -> date:
    """Today's date in Kyiv time (not in the process's time)."""
    return datetime.now(KYIV_TZ).date()


def start_of_day_kyiv(day: date | None = None) -> datetime:
    """Midnight of the given day as an aware value -- comparable with timestamptz."""
    target = day or today_kyiv()
    return datetime(target.year, target.month, target.day, tzinfo=KYIV_TZ)


def days_ago_start(days: int) -> datetime:
    """Midnight of the day N days ago."""
    return start_of_day_kyiv(today_kyiv() - timedelta(days=days))


@overload
def to_kyiv(dt: datetime) -> datetime: ...
@overload
def to_kyiv(dt: None) -> None: ...
def to_kyiv(dt: datetime | None) -> datetime | None:
    """Converts a value from the database to Kyiv time; a naive value is treated as UTC.

    Overloaded so a caller that has already tested the column for NULL is not
    made to test the result again: most of the timestamps in this schema are
    nullable, and `if x: to_kyiv(x).strftime(...)` is the ordinary shape.
    """
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(KYIV_TZ)


def kyiv_day_clock(seen: datetime, now: datetime) -> str:
    """«09:53» for a moment of today, «01.11 о 09:53» for an earlier day.

    Lives here rather than in `station_watch` («ПГ-1», 26.11.2026) so that the
    printer sentences of `print_agent_service`, which `station_watch` imports,
    can say the same words without a cycle. A clock without its date read as
    this morning's outage twice: Monday's 06:00 message on 02.11.2026, and the
    a1_1 tablet on 26.11.2026 saying «востаннє о 17:41» about 24.11.
    A naive value is UTC, as everywhere in this module.
    """
    local = to_kyiv(seen)
    if local.date() == to_kyiv(now).date():
        return local.strftime("%H:%M")
    return local.strftime("%d.%m о %H:%M")


def as_aware(dt: datetime | None) -> datetime:
    """A sort key: None becomes the earliest possible timestamp."""
    return to_kyiv(dt) or EPOCH


def content_disposition(filename: str) -> dict[str, str]:
    """
    Content-Disposition header for a file with a Ukrainian name.

    HTTP headers are latin-1, so Cyrillic in filename killed the response with a
    UnicodeEncodeError (reports would not download at all). Per RFC 5987 we send an
    ASCII fallback plus filename* percent-encoded as UTF-8.
    """
    import re
    from urllib.parse import quote

    stripped = filename.encode("ascii", "ignore").decode("ascii")
    # If nothing meaningful survives dropping the Cyrillic
    # (e.g. "Звіт_2026-08-06.xlsx" -> "__2026-08-06.xlsx"), fall back to a generic name.
    if not re.search(r"[A-Za-z0-9]", stripped.rsplit(".", 1)[0]):
        suffix = filename.rsplit(".", 1)[-1] if "." in filename else "xlsx"
        stripped = f"report.{suffix}"

    # The fallback sits inside a quoted-string (RFC 6266): a `"` in a name
    # (a phone's label «звіт "березень".mp4») would close it early and hand the
    # rest of the header to whoever parses it, so `\` and `"` are escaped and
    # control characters dropped.
    stripped = "".join(ch for ch in stripped if " " <= ch <= "~")
    stripped = stripped.replace("\\", "\\\\").replace('"', '\\"')

    quoted = quote(filename, safe="")
    return {
        "Content-Disposition": f"attachment; filename=\"{stripped}\"; filename*=UTF-8''{quoted}"
    }
