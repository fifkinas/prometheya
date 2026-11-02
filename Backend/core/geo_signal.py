"""The phone's position at the moment it takes a table -- a recorded signal, never a gate («СК-25»).

P-11, decided on Fable 30.10.2026 (D4): when the phone opens the table page the
site asks for the position once and sends it with the claim of the code --
`{lat, lon, accuracy_m}`, or the reason there is none (`denied`,
`unavailable`, `timeout`). It is written on the session row (`geo_*`,
f6a2c9e4b718) and read out on the device list and in the person's journal.

**Never a refusal**, and the reasons are the design's: a mock-location app
fakes it in a tap, indoor accuracy is 50 to 500 m, and a refused permission is
a person's right. So nothing here raises: a body that cannot be read is no
reading at all, and the claim goes on exactly as without one.

**The plant's point is the owner's to set** (`PLANT_LAT`, `PLANT_LON`; unset by
default). Unset, no distance is computed and nothing is said about a point --
only a refused permission is named.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any

OK = "ok"
DENIED = "denied"
UNAVAILABLE = "unavailable"
TIMEOUT = "timeout"
STATES = (OK, DENIED, UNAVAILABLE, TIMEOUT)
NO_POINT_STATES = (DENIED, UNAVAILABLE, TIMEOUT)

# «вхід не з заводу» only past this distance plus the reading's own accuracy:
# a phone inside the hall reads 50 to 500 m off, and the accuracy says how far.
FAR_METRES = 300
# The accuracy is stored as whole metres; a reading claiming worse than this
# is a reading of nothing and is clamped rather than refused.
MAX_ACCURACY_M = 100_000
EARTH_RADIUS_M = 6_371_000.0

PLANT_LAT_ENV = "PLANT_LAT"
PLANT_LON_ENV = "PLANT_LON"

# `X-Geo: lat,lon,acc,state` («СК-33»). The longest honest value is about 45
# characters; past this it is somebody's noise and no reading.
HEADER_MAX_CHARS = 64
HEADER_FIELDS = 4

DENIED_LINE = "геопозиція: відмовлено"


@dataclass(frozen=True, slots=True)
class Geo:
    """One reading: a point with its accuracy, or the state that explains its absence."""

    state: str
    lat: float | None = None
    lon: float | None = None
    accuracy_m: int | None = None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse(raw: Any) -> Geo | None:
    """A reading from whatever the phone sent, or None. Never raises.

    A point needs both coordinates on the globe; the accuracy is optional and
    clamped to [0, MAX_ACCURACY_M]. Without a point, the state must be one of
    the three reasons -- anything else is no reading.
    """
    if not isinstance(raw, dict):
        return None
    lat = _number(raw.get("lat"))
    lon = _number(raw.get("lon"))
    if lat is not None and lon is not None:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return None
        accuracy = _number(raw.get("accuracy_m"))
        metres = None if accuracy is None else int(min(max(accuracy, 0.0), MAX_ACCURACY_M))
        return Geo(state=OK, lat=lat, lon=lon, accuracy_m=metres)
    state = raw.get("state")
    if isinstance(state, str) and state in NO_POINT_STATES:
        return Geo(state=state)
    return None


def from_query(
    lat: str | None, lon: str | None, accuracy_m: str | None, state: str | None
) -> Geo | None:
    """The same reading from the four query parameters `GET /auth/check` takes."""
    if lat is None and lon is None and state is None:
        return None
    return parse({"lat": lat, "lon": lon, "accuracy_m": accuracy_m, "state": state})


def from_header(raw: str | None) -> Geo | None:
    """The same reading from `X-Geo: lat,lon,acc,state` («СК-33»), or None. Never raises.

    The position left the query string because nginx and uvicorn write the path
    and its query into their access logs, and a header into neither. An empty
    field is an absent one: `48.49,35.04,,ok` has no accuracy, `,,,denied` no point.
    """
    if not raw or len(raw) > HEADER_MAX_CHARS:
        return None
    fields = [field.strip() or None for field in raw.split(",")]
    if len(fields) != HEADER_FIELDS:
        return None
    lat, lon, accuracy_m, state = fields
    return parse({"lat": lat, "lon": lon, "accuracy_m": accuracy_m, "state": state})


def plant_point() -> tuple[float, float] | None:
    """The plant's point from the environment, read on every call; None while unset."""
    lat = _number(os.getenv(PLANT_LAT_ENV, "").strip() or None)
    lon = _number(os.getenv(PLANT_LON_ENV, "").strip() or None)
    if lat is None or lon is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def distance_to_plant(lat: float | None, lon: float | None) -> int | None:
    """Whole metres from the plant's point, or None without a point or a plant."""
    plant = plant_point()
    if plant is None or lat is None or lon is None:
        return None
    return round(distance_m(lat, lon, plant[0], plant[1]))


def distance_words(metres: int) -> str:
    """«≈ 500 м», «≈ 3,2 км»: how the journal and «Не з заводу» say a distance."""
    if metres < 1000:
        return f"≈ {metres} м"
    return f"≈ {metres / 1000:.1f} км".replace(".", ",")


def far_metres(
    state: str | None, lat: float | None, lon: float | None, accuracy_m: int | None
) -> int | None:
    """Whole metres when the point is farther from the plant than FAR_METRES plus
    its own accuracy; None for a near point, no point, or a plant with no point set."""
    if state != OK:
        return None
    metres = distance_to_plant(lat, lon)
    if metres is None or metres <= FAR_METRES + (accuracy_m or 0):
        return None
    return metres


def place_line(
    state: str | None, lat: float | None, lon: float | None, accuracy_m: int | None
) -> str | None:
    """What the device list and the journal say about a reading, or None for nothing to say.

    «вхід не з заводу (≈ 3,2 км)» when the point is farther from the plant
    than FAR_METRES plus its own accuracy; «геопозиція: відмовлено» for a
    refused permission. A near point, an unavailable or timed-out reading, a
    plant whose point is unset -- nothing is said.
    """
    if state == DENIED:
        return DENIED_LINE
    metres = far_metres(state, lat, lon, accuracy_m)
    if metres is None:
        return None
    return f"вхід не з заводу ({distance_words(metres)})"
