"""The Hik-Connect for Teams OpenAPI as data: paths and payload shapes, and nothing else («ХК-1»).

**The only module that knows a path or a field name of the portal's API.** The
gateway (`services/hik_gateway.py`) owns the HTTP -- the token cache, the domain,
the header, the spacing, the retries, quarantine -- and asks this module what to
send and how to read the answer. «ХК-2» rewrites this file from the «Hik-Connect
for Teams OpenAPI Developer Guide» the day the owner's PDF lands; nothing else in
the repository should need to change for it.

**What is known, and how well** (the API census of 17.10.2026, its marks kept):

  * The token call -- `POST {base}/api/hccgw/platform/v1/token/get` with
    `{"appKey", "secretKey"}`, answered with `data.accessToken`,
    `data.expireTime` and `data.areaDomain`; every later call goes to that
    `areaDomain` with the header `Token: <accessToken>` -- is **[secondary]**:
    read in a public GitHub issue (pergolafabio/Hikvision-Addons #282) and a
    third-party client, not in the guide. It is shipped because a wrong guess
    here costs one refused call and a red card, never a wrong write.
  * The unit of `expireTime` is not stated anywhere readable **[unverified]**,
    so `token_ttl` reads it by magnitude and falls back to an hour.
  * The three lists -- departments, access levels, persons («ХК-2a») -- are
    **[third-party, unverified]**: paths from a third-party reference that
    could not be opened, field names read defensively, every key set logged
    at DEBUG. A read cannot open a door, so a wrong guess costs a refusal the
    probe (`scripts/hik_probe.py`) prints as «path unknown», never a write.
  * Every write and the face read are **not public**: the guide (V2.13.0, 356
    pages) is behind the account login. Each of them raises
    `HikContractPending` with its own name until «ХК-2b». A guessed endpoint is
    worse than a typed refusal: a wrong path that happened to answer 200 would
    be a write nobody can see, into a system that opens a door.

No HTTP here: a request is a value (`ApiCall`), an answer is a dictionary the
gateway already decoded. The one side effect is the DEBUG line of key names.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from core.logger import logger
from core.timeutils import KYIV_TZ, to_kyiv
from services.hik_types import (
    HikAuthError,
    HikCatalogItem,
    HikContractPending,
    HikRef,
    HikRefused,
    PortalDepartment,
    PortalPerson,
)

# The EU host the census found [secondary]; the Actions variable `HIK_API_BASE`
# overrides it. Ukraine has no host of its own that anybody could find.
DEFAULT_BASE = "https://ieu.hikcentralconnect.com"

TOKEN_PATH = "/api/hccgw/platform/v1/token/get"  # noqa: S105 — a URL path, not a secret

# The header later calls carry the token in -- not `Authorization: Bearer`.
TOKEN_HEADER = "Token"  # noqa: S105 — a header name, not a secret

# When `expireTime` cannot be read, the token is kept this long: a re-fetch is
# one call, and an hour is short enough that a revoked key is noticed the same
# morning.
FALLBACK_TTL_SECONDS = 3600
# Kept this much shorter than the portal says, so a call never leaves with a
# token that dies on the way (the design's «expireTime − 10 min»).
EXPIRY_MARGIN_SECONDS = 600
# Never cached for longer than this, whatever the portal answers: the census's
# «≈ 7 days» is [unverified], and a week-old cache outliving a key rotation is
# the failure worth bounding.
MAX_TTL_SECONDS = 6 * 24 * 3600
MIN_TTL_SECONDS = 60


@dataclass(frozen=True)
class ApiCall:
    """One request, as data: the gateway adds the host, the token and the retries."""

    method: str
    path: str
    json: dict[str, Any] | None = None
    params: dict[str, Any] | None = None


@dataclass(frozen=True)
class TokenAnswer:
    access_token: str
    expire_time: Any
    area_domain: str | None


# --------------------------------------------------------------------------
# The token -- [secondary], see the module docstring.
# --------------------------------------------------------------------------


def token_call(app_key: str, secret_key: str) -> ApiCall:
    return ApiCall("POST", TOKEN_PATH, json={"appKey": app_key, "secretKey": secret_key})


def parse_token(body: Any) -> TokenAnswer:
    """`data.accessToken`, `data.expireTime`, `data.areaDomain` out of the answer.

    An answer without a token is the keys refused, whatever the status code said:
    the caller stops the run and the card goes red. The portal's own words, if it
    sent any, travel in the error -- never the body.
    """
    data = body.get("data") if isinstance(body, dict) else None
    token = data.get("accessToken") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        raise HikAuthError(portal_message(body) or "відповідь без токена")
    domain = data.get("areaDomain") if isinstance(data, dict) else None
    return TokenAnswer(
        access_token=token,
        expire_time=data.get("expireTime") if isinstance(data, dict) else None,
        area_domain=domain if isinstance(domain, str) and domain.strip() else None,
    )


def seconds_left(expire_time: Any, now_epoch: float) -> int | None:
    """What `expireTime` says is left of the token, in seconds, or None.

    [unverified] unit, so read by magnitude: past 10^12 it is epoch
    milliseconds, past 10^9 epoch seconds, anything smaller a lifetime in
    seconds. None when it cannot be read or is already over.
    """
    if isinstance(expire_time, bool):
        return None
    try:
        value = float(expire_time)
    except (TypeError, ValueError):
        return None
    if value > 1e12:
        remaining = value / 1000 - now_epoch
    elif value > 1e9:
        remaining = value - now_epoch
    else:
        remaining = value
    return int(remaining) if remaining > 0 else None


def token_ttl(expire_time: Any, now_epoch: float) -> int:
    """How long to keep a token, in seconds: `seconds_left` less the margin,
    bounded; unreadable or already over, `FALLBACK_TTL_SECONDS`."""
    remaining = seconds_left(expire_time, now_epoch)
    if remaining is None:
        return FALLBACK_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, remaining - EXPIRY_MARGIN_SECONDS))


# Said when the token named a host the token itself must not travel to.
NOT_HTTPS = "портал назвав адресу без https - запит не надіслано"


def domain_url(area_domain: str | None, base: str) -> str:
    """The host every call after the token goes to: the one the token named.

    Whether `areaDomain` carries its scheme is not documented, so a bare host
    gets `https://`; no domain at all keeps the base the token was asked of.
    Any other scheme is refused before the token is sent anywhere: every later
    call carries it in a header, and `http://` would hand it to the wire in
    clear (amendment I, the lows).
    """
    if not area_domain:
        return base.rstrip("/")
    domain = area_domain.strip().rstrip("/")
    if "://" not in domain:
        domain = f"https://{domain}"
    if not domain.lower().startswith("https://"):
        raise HikRefused("ERP", NOT_HTTPS)
    return domain


# The width of `hik_persons.last_error`: a portal sentence is cut to it after
# the scrub.
MESSAGE_WIDTH = 300


def portal_message(body: Any) -> str | None:
    """The portal's own sentence in an answer, if one of the usual fields holds it.

    [unverified] field names. Whole: the gateway scrubs the keys out first and
    only then cuts it to `MESSAGE_WIDTH` -- a cut first would leave the prefix
    of a key that straddled the boundary.
    """
    if not isinstance(body, dict):
        return None
    for key in ("message", "msg", "errorMsg", "errorMessage"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    code = body.get("errorCode")
    if code not in (None, "", "0", 0):
        return f"код {code}"
    return None


# --------------------------------------------------------------------------
# The read side («ХК-2a», 18.10.2026) -- [third-party, unverified]: the three
# paths come from a third-party reference (hikconnectapi.syscom.mx, V2.11.800)
# that answered 403 at census time, and every field name below is a hypothesis.
# The probe (`scripts/hik_probe.py`) is what confirms or corrects them on the
# plant; «ХК-2b» rewrites this block from the guide. A path the portal refuses
# is «path unknown» -- never a guessed variant -- and a shape none of the
# readers recognises is `HikContractPending` with the keys it carried.
# --------------------------------------------------------------------------

DEPARTMENTS_PATH = "/api/hccgw/person/v1/groups/search"
ACCESS_LEVELS_PATH = "/api/hccgw/acspm/v1/accesslevel/list"
PERSONS_PATH = "/api/hccgw/person/v1/persons/search"

# [unverified] The page size: 100 is the largest any documented list of this
# API takes (the device list). A portal that allows less answers fewer rows and
# `next_page` still walks it, by the total or by a short page.
PAGE_SIZE = 100
# A list longer than this is a paging loop, not a staff: the portal holds 100
# persons on the plant's licence (amendment C), so 50 pages is far past real.
MAX_PAGES = 50

# Where a list's rows may sit under `data`, in the order tried.
_ROW_KEYS = (
    "list",
    "records",
    "persons",
    "personList",
    "groups",
    "groupList",
    "accessLevels",
    "accessLevelList",
    "rows",
    "items",
)
_TOTAL_KEYS = ("total", "totalCount", "totalNum", "count")

_PERSON_ID_KEYS = ("personId", "personID", "id")
_PERSON_CODE_KEYS = ("personCode", "employeeNo", "employeeNoString", "personNo", "code")
_FIRST_NAME_KEYS = ("firstName", "givenName")
_LAST_NAME_KEYS = ("lastName", "familyName", "surname")
_FULL_NAME_KEYS = ("personName", "name", "fullName")
_FACE_FLAG_KEYS = ("hasFace", "faceExist", "isFaceExist")
_FACE_URL_KEYS = ("faceUrl", "facePicUrl", "faceURL")
_GROUP_ID_KEYS = ("groupId", "groupID", "departmentId", "orgId")
_GROUP_NAME_KEYS = ("groupName", "departmentName", "name")
_LEVEL_ID_KEYS = ("accessLevelId", "accessLevelID", "levelId")
_LEVEL_IDS_KEYS = ("accessLevelIds", "accessLevelIdList", "accessLevelList", "accessLevels")
_LEVEL_NAME_KEYS = ("accessLevelName", "levelName", "name")
_VALID_BEGIN_KEYS = ("beginTime", "startTime", "validBeginTime", "effectiveStartTime")
_VALID_END_KEYS = ("endTime", "validEndTime", "effectiveEndTime", "expireTime", "validTo")


def _page_call(path: str, page: int) -> ApiCall:
    return ApiCall("POST", path, json={"pageNo": page, "pageSize": PAGE_SIZE})


def _refused_in_body(body: Any) -> None:
    """A 200 that says no: the envelope's `errorCode` other than "0"."""
    if not isinstance(body, dict):
        return
    code = body.get("errorCode")
    if code in (None, "", "0", 0) and body.get("success") is not False:
        return
    raise HikRefused(str(code) if code not in (None, "") else 200, portal_message(body) or "")


def _keys(value: Any) -> list[str]:
    return sorted(str(key) for key in value) if isinstance(value, dict) else []


def _found_rows(data: Any) -> Any:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return next((data[key] for key in _ROW_KEYS if isinstance(data.get(key), list)), None)
    return None


def key_sets(body: Any) -> dict[str, list[str]]:
    """The key names of an answer, of its `data` and of its first row.

    Names only, never a value: the probe prints them so the owner's paste shows
    the guide's real field names, and the log keeps them at DEBUG.
    """
    data = body.get("data") if isinstance(body, dict) else None
    rows = _found_rows(data)
    first = rows[0] if isinstance(rows, list) and rows else None
    return {"answer": _keys(body), "data": _keys(data), "row": _keys(first)}


def _rows(body: Any, operation: str) -> list[dict[str, Any]]:
    """The rows of one page, wherever under `data` they sit; the key sets
    (`key_sets`) go to the log at DEBUG."""
    _refused_in_body(body)
    data = body.get("data") if isinstance(body, dict) else None
    rows = _found_rows(data)
    if rows is None or not all(isinstance(row, dict) for row in rows):
        seen = _keys(data) if isinstance(data, dict) else _keys(body)
        raise HikContractPending(f"{operation}: keys seen {seen}")
    keys = key_sets(body)
    logger.debug(
        "[HIK] %s keys: answer %s, data %s, row %s",
        operation,
        keys["answer"],
        keys["data"],
        keys["row"],
    )
    return list(rows)


def _text(row: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """The first of `keys` that holds a value, as text; numbers count (ids)."""
    for key in keys:
        value = row.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int | str):
            text = str(value).strip()
            if text:
                return text
    return None


def _present(row: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return any(key in row for key in keys)


def _first_level(row: dict[str, Any]) -> tuple[str | None, str | None]:
    """A level on a row as (id, name): one id, or the first of a list of ids or
    of `{id, name}` items."""
    single = _text(row, _LEVEL_ID_KEYS)
    if single is not None:
        return single, _text(row, ("accessLevelName", "levelName"))
    for key in _LEVEL_IDS_KEYS:
        value = row.get(key)
        if not isinstance(value, list) or not value:
            continue
        first = value[0]
        if isinstance(first, dict):
            return _text(first, (*_LEVEL_ID_KEYS, "id")), _text(first, _LEVEL_NAME_KEYS)
        if isinstance(first, int | str) and not isinstance(first, bool):
            return str(first), None
    return None, None


def _day(value: Any) -> date | None:
    """A period's end as a Kyiv date: ISO text, a date, or epoch seconds or
    milliseconds by magnitude -- the unit is [unverified] like the token's."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 1e12 else value
        try:
            return datetime.fromtimestamp(seconds, tz=KYIV_TZ).date()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                return None
        return to_kyiv(moment).date() if moment.tzinfo else moment.date()
    return None


def next_page(body: Any, page: int, *, operation: str = "list_persons") -> int | None:
    """The page after `page`, or None on the last one.

    By the total when the answer names one, else by a page shorter than asked.
    A portal that answers fewer rows than asked while its total says more
    follow pages by a smaller size than ours: the next `pageNo` would skip rows,
    so the list stops as pending rather than come back short. Past `MAX_PAGES`
    the paging is broken, not the staff large: pending as well, never a loop.
    """
    data = body.get("data") if isinstance(body, dict) else None
    rows = _rows(body, operation)
    if isinstance(data, dict) and data.get("hasNextPage") is False:
        return None
    total = None
    if isinstance(data, dict):
        total = next(
            (
                data[key]
                for key in _TOTAL_KEYS
                if isinstance(data.get(key), int) and not isinstance(data.get(key), bool)
            ),
            None,
        )
    if total is not None:
        if not rows or page * PAGE_SIZE >= total:
            return None
        if len(rows) < PAGE_SIZE:
            raise HikContractPending(f"{operation}: pages of {len(rows)}, not {PAGE_SIZE}")
    elif len(rows) < PAGE_SIZE:
        return None
    if page >= MAX_PAGES:
        raise HikContractPending(f"{operation}: more than {MAX_PAGES} pages")
    return page + 1


def list_departments_call(page: int = 1) -> ApiCall:
    """POST `/api/hccgw/person/v1/groups/search`, `{pageNo, pageSize}`.

    [third-party, unverified — confirm against the guide]
    """
    return _page_call(DEPARTMENTS_PATH, page)


def parse_departments(body: Any) -> list[PortalDepartment]:
    """Each department with the access level it carries (amendment I, H-1).

    [third-party, unverified — confirm against the guide] `groupId` / `groupName`;
    the level as `accessLevelId`, `accessLevelIds` or a list of `{id, name}`.
    `level_known` says whether the row carried any level field at all -- a row
    without one is «nobody can say», which adds nobody, never «no level».
    """
    departments: list[PortalDepartment] = []
    for row in _rows(body, "list_departments"):
        department_id = _text(row, (*_GROUP_ID_KEYS, "id"))
        if department_id is None:
            continue
        level_id, level_name = _first_level(row)
        departments.append(
            PortalDepartment(
                department_id,
                _text(row, _GROUP_NAME_KEYS) or department_id,
                access_level_id=level_id,
                access_level_name=level_name,
                level_known=_present(row, (*_LEVEL_ID_KEYS, *_LEVEL_IDS_KEYS)),
            )
        )
    return departments


def list_access_levels_call(page: int = 1) -> ApiCall:
    """POST `/api/hccgw/acspm/v1/accesslevel/list`, `{pageNo, pageSize}`.

    [third-party, unverified — confirm against the guide] -- the request is not
    in any public source; the paging pair is the other lists' and may be ignored.
    """
    return _page_call(ACCESS_LEVELS_PATH, page)


def parse_access_levels(body: Any) -> list[HikCatalogItem]:
    """[third-party, unverified — confirm against the guide] `accessLevelId` /
    `accessLevelName`, else `id` / `name`."""
    levels: list[HikCatalogItem] = []
    for row in _rows(body, "list_access_levels"):
        level_id = _text(row, (*_LEVEL_ID_KEYS, "id"))
        if level_id is not None:
            levels.append(HikCatalogItem(level_id, _text(row, _LEVEL_NAME_KEYS) or level_id))
    return levels


def list_persons_call(page: int) -> ApiCall:
    """POST `/api/hccgw/person/v1/persons/search`, `{pageNo, pageSize}`.

    [third-party, unverified — confirm against the guide]
    """
    return _page_call(PERSONS_PATH, page)


def parse_persons(body: Any) -> list[PortalPerson]:
    """Each person with their department and effective period (amendment I, H-2).

    [third-party, unverified — confirm against the guide] `personId`,
    `personCode` (the «Идентификатор»), the name as two fields or one
    `personName`, `groupId`, the period as `beginTime` / `endTime` or alike,
    the face as a flag or a picture URL. A row with neither an id nor a code
    is skipped: nothing could name it.

    `has_validity` is True when the row carries one of the guessed period keys
    and None when it carries none -- never False. Until «ХК-2b» confirms the
    key names, a missing key may be a name not guessed rather than a person
    without a period, and None keeps the leaver `pending` with
    «спосіб визначить проба» instead of sending them to «Архів» or to
    `failed` on a guess (the «ХК-1b» review). An end that is there but is not a day is
    `validity_unreadable`.
    """
    persons: list[PortalPerson] = []
    for row in _rows(body, "list_persons"):
        person_id = _text(row, _PERSON_ID_KEYS)
        code = _text(row, _PERSON_CODE_KEYS)
        if person_id is None and code is None:
            continue
        face: bool | None = None
        flag = next((row[key] for key in _FACE_FLAG_KEYS if isinstance(row.get(key), bool)), None)
        if flag is not None:
            face = flag
        elif _present(row, _FACE_URL_KEYS):
            face = bool(_text(row, _FACE_URL_KEYS))
        level_id, _ = _first_level(row)
        has_validity = True if _present(row, (*_VALID_BEGIN_KEYS, *_VALID_END_KEYS)) else None
        end = next((row[key] for key in _VALID_END_KEYS if key in row), None)
        valid_until = _day(end) if has_validity else None
        unreadable = bool(has_validity) and valid_until is None and end not in (None, "")
        persons.append(
            PortalPerson(
                code=code,
                first_name=_text(row, _FIRST_NAME_KEYS) or "",
                last_name=_text(row, _LAST_NAME_KEYS) or "",
                person_id=person_id,
                face=face,
                access_level_id=level_id,
                full_name=_text(row, _FULL_NAME_KEYS) or "",
                department_id=_text(row, _GROUP_ID_KEYS),
                has_validity=has_validity,
                valid_until=valid_until,
                validity_unreadable=unreadable,
            )
        )
    return persons


# --------------------------------------------------------------------------
# The writes and the face read wait for the guide («ХК-2b»). Each call raises
# before a byte is built, so the gateway never fetches a token for a call it
# cannot make; each reader waits beside its call.
# --------------------------------------------------------------------------


def add_person_call(
    code: str,
    first_name: str,
    last_name: str,
    full_name: str,
    department_id: str | None,
) -> ApiCall:
    """Both name forms are given (amendment B): the two fields for a portal that
    stores two, `full_name` («Прізвище Ім'я») for one that stores one `personName`.
    `code` is sent only if the API lets the caller set it."""
    raise HikContractPending("add_person")


def parse_added_person(body: Any, code: str) -> HikRef:
    """The person just added as the portal stored them: the platform's id, and the
    code -- the one sent, the one the platform generated, or None for none."""
    raise HikContractPending("add_person")


def rename_person_call(
    code: str | None, person_id: str | None, first_name: str, last_name: str, full_name: str
) -> ApiCall:
    raise HikContractPending("rename_person")


def grant_access_call(code: str | None, person_id: str | None, level_id: str) -> ApiCall:
    """A personal level on a person. The reconciler never sends it (amendment I,
    H-1): the door is the department's, and a personal level would be a second
    source of access a move to «Архів» leaves standing."""
    raise HikContractPending("grant_access")


def already_assigned(refusal: HikRefused) -> bool:
    """Whether a refused grant means «that level is already on the person».

    Unused by the reconciler since amendment I (it grants no personal level);
    kept for «ХК-2b», which reads the portal's code for it from the guide. A
    refusal stays a refusal until somebody has seen what that one looks like.
    """
    return False


def set_validity_call(
    code: str | None, person_id: str | None, ends_on: date | None
) -> ApiCall | None:
    """The person's effective period ended on `ends_on`, or reopened with None.

    The first way to take a door away (amendment D): the level sits on the
    department, so the period is what can end one person's access. None instead
    of a call means the API has no period for a person -- the gateway then
    answers False without a request, and the reconciler tries the next way.
    """
    raise HikContractPending("set_validity")


def move_person_call(code: str | None, person_id: str | None, department_id: str | None) -> ApiCall:
    """The person moved to another department; None is the team's root, where
    `add_person` puts people without a department. The second way: the move
    to «Архів», a department with no access level -- and, back into the
    configured department, the way a door is given (amendment I, H-1)."""
    raise HikContractPending("move_person")


def revoke_access_call(code: str | None, person_id: str | None) -> ApiCall:
    """The person's own access levels unassigned. Not a way of taking a door
    (amendment I): under a department's level it takes nothing away. «ХК-2b»
    sends it as the extra step after either way when the read-back shows a
    personal level on a leaver; its refusal does not fail the revoke. The
    person and the face stay in place."""
    raise HikContractPending("revoke_access")


def upload_face_call(code: str | None, person_id: str | None, jpeg: bytes) -> ApiCall:
    raise HikContractPending("upload_face")


def face_state_call(code: str | None, person_id: str | None) -> ApiCall:
    raise HikContractPending("face_state")


def parse_face_state(body: Any) -> bool | None:
    raise HikContractPending("face_state")


# What «ХК-2b» owes, by the operation names `HikContractPending` carries.
# Whether a door can be taken is no longer a flag here: each person read says
# whether their record carries period fields (`PortalPerson.has_validity`,
# amendment I, H-2).
PENDING_OPERATIONS: tuple[str, ...] = (
    "add_person",
    "rename_person",
    "grant_access",
    "set_validity",
    "move_person",
    "revoke_access",
    "upload_face",
    "face_state",
)
