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
  * Every person, department, access-level and face operation is **not public**:
    the guide (V2.13.0, 356 pages) is behind the account login. Each of them
    raises `HikContractPending` with its own name. A guessed endpoint is worse
    than a typed refusal: a wrong path that happened to answer 200 would be a
    write nobody can see, into a system that opens a door.

No HTTP here and no I/O: a request is a value (`ApiCall`), an answer is a
dictionary the gateway already decoded.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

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


def token_ttl(expire_time: Any, now_epoch: float) -> int:
    """How long to keep a token, in seconds, from whatever `expireTime` holds.

    [unverified] unit, so read by magnitude: past 10^12 it is epoch
    milliseconds, past 10^9 epoch seconds, anything smaller a lifetime in
    seconds. Unreadable, or already over: `FALLBACK_TTL_SECONDS`.
    """
    try:
        value = float(expire_time)
    except (TypeError, ValueError):
        return FALLBACK_TTL_SECONDS
    if value > 1e12:
        remaining = value / 1000 - now_epoch
    elif value > 1e9:
        remaining = value - now_epoch
    else:
        remaining = value
    ttl = int(remaining) - EXPIRY_MARGIN_SECONDS
    if remaining <= 0:
        return FALLBACK_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, ttl))


# Said when the token named a host the token itself must not travel to.
NOT_HTTPS = "портал назвав адресу без https — запит не надіслано"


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


def portal_message(body: Any) -> str | None:
    """The portal's own sentence in an answer, if one of the usual fields holds it.

    [unverified] field names; at most 300 characters, the width of
    `hik_persons.last_error`.
    """
    if not isinstance(body, dict):
        return None
    for key in ("message", "msg", "errorMsg", "errorMessage"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    code = body.get("errorCode")
    if code not in (None, "", "0", 0):
        return f"код {code}"
    return None


# --------------------------------------------------------------------------
# Everything else waits for the guide («ХК-2»). Each call raises before a byte
# is built, so the gateway never fetches a token for a call it cannot make; each
# reader waits beside its call.
# --------------------------------------------------------------------------


def list_departments_call() -> ApiCall:
    raise HikContractPending("list_departments")


def parse_departments(body: Any) -> list[PortalDepartment]:
    raise HikContractPending("list_departments")


def list_access_levels_call() -> ApiCall:
    raise HikContractPending("list_access_levels")


def parse_access_levels(body: Any) -> list[HikCatalogItem]:
    raise HikContractPending("list_access_levels")


def list_persons_call(page: int) -> ApiCall:
    raise HikContractPending("list_persons")


def parse_persons(body: Any) -> list[PortalPerson]:
    raise HikContractPending("list_persons")


def next_page(body: Any, page: int) -> int | None:
    """The page after `page`, or None on the last one."""
    raise HikContractPending("list_persons")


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


# Whether the read side has told us if a person carries validity fields
# (amendment I, H-2). False until «ХК-2a» reads the person list: till then a
# door that must be taken stays `pending` with «спосіб визначить проба» --
# never `revoked` on a guess, never `failed` for a way nobody has looked for.
REVOKE_WAY_KNOWN = False


# What «ХК-2» owes, by the operation names `HikContractPending` carries.
PENDING_OPERATIONS: tuple[str, ...] = (
    "list_departments",
    "list_access_levels",
    "list_persons",
    "add_person",
    "rename_person",
    "grant_access",
    "set_validity",
    "move_person",
    "revoke_access",
    "upload_face",
    "face_state",
)
