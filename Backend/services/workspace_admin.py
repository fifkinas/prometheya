"""Google Workspace: a shared mailbox's new password, and nothing else.

«И-5c» (confirmed 24.10.2026 on Fable; the «И-5» block's decision 9 plus two
additions). The owner's line of 03.09.2026 asked for one button that changes
the password of every mailbox a leaver knew. Google Workspace is the one
service the plant uses that can do that by API (the Directory API's
`users.update` + `users.signOut`); everything else stays a manual step of the
checklist.

«И-5c-fix» (designed 24.10.2026 15:15 on Fable, the owner's «a» on «В-37»):
the boundary of what this module may touch is GOOGLE's, not this code's. The
dedicated admin's role is scoped («Ш-16») to the organisational unit
«Спільні скриньки», so `users.update` on a personal mailbox is refused by Google
whatever `account_address` says -- a MANAGE_ACCESSES holder who types a
colleague's address into an access gets a 403, said as `OUTSIDE_SCOPE`. Code
cannot be that boundary: anybody who can change the code or read the key could
change the check with it. The code adds a belt on top: `rotate()` refuses, before
Google is asked, any address that is some person's `workers.email`
(`PERSONAL`). The leaver's own account is no longer suspended from here at all
-- that is a hand step of the checklist with the admin-console link
(`console_url`), because a person edits `workers.email` in «Мій профіль».

The credential is a SEPARATE service account from the Drive one
(`gdrive_service.SA_FILE`): its key, `Backend/secrets/workspace.json`, is
written by `deploy.yml` from `GOOGLE_WORKSPACE_SA_JSON`, and it acts as the
dedicated admin `GOOGLE_WORKSPACE_ADMIN_SUBJECT` names -- a user holding a
custom role with only «Users: Read, Update», never a super admin. Google
refuses a delegated admin's change to a super admin, so the owner's account is
out of reach by construction; the code refuses it a second time below. The
company's domain is the subject's.

Two acts and nothing else:

  * `ready()` -- whether the automatic buttons may be drawn at all: the key
    file, a subject that is an address, no quarantine. Reads no network.
  * `rotate(address)` -- a generated 20-character password set on the
    account with `changePasswordAtNextLogin: False`, then every session of
    the account ended. The password is returned to the caller and to nobody
    else: it is never logged, journaled or stored (decision 10).
Every refusal is a `WorkspaceRefusalError` with one Ukrainian sentence and a code:
no key, Google's 403 (the address is outside the OU the role is scoped to), 404
(no such account), a protected target (the subject itself, the owner's own
address, any admin), a person's own address, an address outside the domain,
Google not answering.

The client is built by `_directory()`, which calls `build` -- the tests
replace `build` and `_load_credentials` (and the autouse guard in
`tests/conftest.py` makes `build` refuse), so no test reaches Google.
"""

import asyncio
import os
import re
import secrets
import string
import urllib.parse
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from core.errors import ConflictError
from core.logger import logger
from core.quarantine import QuarantineRefusalError, is_quarantined, refuse_in_quarantine

SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.user",
    "https://www.googleapis.com/auth/admin.directory.user.security",
]

_ROOT_DIR = Path(__file__).resolve().parent.parent
SECRETS_DIR = _ROOT_DIR / "secrets"
# Written by deploy.yml from GOOGLE_WORKSPACE_SA_JSON; never the Drive key.
KEY_FILE = SECRETS_DIR / "workspace.json"
SUBJECT_ENV = "GOOGLE_WORKSPACE_ADMIN_SUBJECT"

# The same shape the schema checks (`ck_shared_accesses_address_format`).
ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+$")

PASSWORD_LENGTH = 20
# No quotes, backslashes or spaces: the password is pasted by hand into the
# vault and, sometimes, into a phone's mail app.
_SYMBOLS = "!#%+-=?@_"
_ALPHABET = string.ascii_letters + string.digits + _SYMBOLS

NO_KEY = (
    "Автоматична зміна недоступна: ключ Workspace не налаштовано — змініть пароль "
    "вручну і натисніть «Виконано»"
)
# Google's 403. With the role scoped to the OU («Ш-16») this is what an address
# outside it gets -- a personal mailbox above all («И-5c-fix»).
OUTSIDE_SCOPE = (
    "Google відмовив: адреса не в підрозділі «Спільні скриньки» — пароль особистої "
    "скриньки ERP не змінює"
)
# The belt: the address is some person's `workers.email`.
PERSONAL = "Це адреса людини, не спільної скриньки"
NOT_FOUND = "Google: акаунт {address} не знайдено — перевірте адресу в реєстрі «Доступи»"
PROTECTED = (
    "Акаунт {address}: цей акаунт не змінюється автоматично — змініть його вручну в консолі Google"
)
OUTSIDE = "Адреса {address} не з домену компанії ({domain}) — такий акаунт змінюють вручну"
BAD_ADDRESS = "Адреса акаунта має вигляд name@domain"
QUARANTINED = "Це резервний сервер (QUARANTINE=1): акаунти Google звідси не змінюються"
NO_ANSWER = "Google не відповів ({kind}) — спробуйте ще раз за хвилину"


class WorkspaceRefusalError(ConflictError):
    """Google was not asked, or said no. `code` names which, for the screen."""


class Rotation(NamedTuple):
    """What a rotation hands back once. `password` goes to the response and nowhere else."""

    password: str
    signed_out: bool


def subject() -> str | None:
    """The dedicated admin the service account acts as, or None when unset or malformed."""
    value = (os.getenv(SUBJECT_ENV) or "").strip().lower()
    return value if ADDRESS.match(value) else None


def domain() -> str | None:
    """The company's domain: the subject's."""
    admin = subject()
    return admin.split("@", 1)[1] if admin else None


def ready() -> bool:
    """Whether «Змінити автоматично» may be offered. No network."""
    return KEY_FILE.exists() and subject() is not None and not is_quarantined()


def normalise(address: str | None) -> str | None:
    """An address as the registry stores it: trimmed, lower-cased, None when blank."""
    value = (address or "").strip().lower()
    return value or None


def in_domain(address: str | None) -> bool:
    """Whether the address is an account of the company's own Workspace."""
    company = domain()
    value = normalise(address)
    return bool(company and value and ADDRESS.match(value) and value.endswith("@" + company))


def console_url(address: str) -> str:
    """The admin console's user search for one address: the hand step's link."""
    return "https://admin.google.com/ac/users?q=" + urllib.parse.quote(address, safe="@")


def generate_password() -> str:
    """Twenty characters from `secrets`, with a lower, an upper, a digit and a symbol."""
    while True:
        candidate = "".join(secrets.choice(_ALPHABET) for _ in range(PASSWORD_LENGTH))
        if (
            any(c.islower() for c in candidate)
            and any(c.isupper() for c in candidate)
            and any(c.isdigit() for c in candidate)
            and any(c in _SYMBOLS for c in candidate)
        ):
            return candidate


def _load_credentials(path: Path, admin: str) -> Any:
    """The service account's key, acting as the dedicated admin (domain-wide delegation)."""
    creds = service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)
    return creds.with_subject(admin)


def _directory() -> Any:
    """A Directory API client, or the refusal that says why there is none."""
    admin = subject()
    if admin is None or not KEY_FILE.exists():
        raise WorkspaceRefusalError(NO_KEY, code="workspace_no_key")
    try:
        creds = _load_credentials(KEY_FILE, admin)
    except Exception as exc:
        # The type only: a loader's message may quote what it failed to parse.
        logger.error("[WORKSPACE] %s does not load: %s", KEY_FILE.name, type(exc).__name__)
        raise WorkspaceRefusalError(NO_KEY, code="workspace_no_key") from None
    return build("admin", "directory_v1", credentials=creds, cache_discovery=False)


def _target(address: str | None, protected: Iterable[str | None]) -> str:
    """The account an act may touch, or the refusal that names why not."""
    value = normalise(address)
    if value is None or not ADDRESS.match(value):
        raise WorkspaceRefusalError(BAD_ADDRESS, code="workspace_bad_address")
    company = domain()
    if company is None:
        raise WorkspaceRefusalError(NO_KEY, code="workspace_no_key")
    if not value.endswith("@" + company):
        raise WorkspaceRefusalError(
            OUTSIDE.format(address=value, domain=company), code="workspace_outside_domain"
        )
    untouchable = {normalise(p) for p in protected} | {subject()}
    if value in untouchable:
        raise WorkspaceRefusalError(PROTECTED.format(address=value), code="workspace_protected")
    return value


def _status(exc: HttpError) -> int:
    try:
        return int(exc.resp.status)
    except (AttributeError, TypeError, ValueError):
        return 0


def _refusal(exc: Exception, address: str) -> WorkspaceRefusalError:
    """Google's answer said as one sentence. Never quotes the request body."""
    if isinstance(exc, HttpError):
        status = _status(exc)
        if status == 403:
            return WorkspaceRefusalError(OUTSIDE_SCOPE, code="workspace_outside_scope")
        if status == 404:
            return WorkspaceRefusalError(
                NOT_FOUND.format(address=address), code="workspace_not_found"
            )
        return WorkspaceRefusalError(
            NO_ANSWER.format(kind=f"HTTP {status}"), code="workspace_failed"
        )
    return WorkspaceRefusalError(NO_ANSWER.format(kind=type(exc).__name__), code="workspace_failed")


def _guard(what: str) -> None:
    try:
        refuse_in_quarantine(what)
    except QuarantineRefusalError:
        raise WorkspaceRefusalError(QUARANTINED, code="workspace_quarantine") from None


def _refuse_admin(users: Any, target: str) -> None:
    """A super admin or a delegated admin is never changed automatically."""
    found = users.get(userKey=target, projection="basic").execute()
    if found.get("isAdmin") or found.get("isDelegatedAdmin"):
        raise WorkspaceRefusalError(PROTECTED.format(address=target), code="workspace_protected")


async def _run(work: Callable[[], Any], target: str) -> Any:
    """A synchronous Google call off the event loop (invariant 21), its failure typed."""
    try:
        return await asyncio.to_thread(work)
    except WorkspaceRefusalError:
        raise
    except Exception as exc:
        logger.warning("[WORKSPACE] %s: %s", target, type(exc).__name__)
        raise _refusal(exc, target) from None


async def rotate(
    address: str | None,
    *,
    protected: Iterable[str | None] = (),
    personal: Iterable[str | None] = (),
) -> Rotation:
    """A new password on a shared mailbox, then every session of it ended.

    `personal` is every `workers.email` the caller found for this address: one
    match and the rotation is refused before a client is even built («И-5c-fix»,
    the belt; Google's OU scope is the boundary).

    The order is Google's: the account is read (refused when it is an admin),
    the password set, the sessions ended. A failure before the password is set
    leaves the old one and raises. A failure of the sign-out alone does NOT
    raise -- the password is already changed and exists nowhere but in this
    return value, so losing it would lock everyone out of the mailbox; the
    caller is told `signed_out=False` and keeps the step open.
    """
    _guard("Workspace: зміна пароля")
    target = _target(address, protected)
    if target in {normalise(p) for p in personal}:
        raise WorkspaceRefusalError(PERSONAL, code="workspace_personal")
    client = _directory()
    password = generate_password()

    def change() -> None:
        users = client.users()
        _refuse_admin(users, target)
        users.update(
            userKey=target, body={"password": password, "changePasswordAtNextLogin": False}
        ).execute()

    await _run(change, target)
    logger.info("[WORKSPACE] Password of %s rotated", target)
    try:
        await _run(lambda: client.users().signOut(userKey=target).execute(), target)
    except WorkspaceRefusalError as refusal:
        logger.warning("[WORKSPACE] Sign-out of %s failed: %s", target, refusal.code)
        return Rotation(password, signed_out=False)
    return Rotation(password, signed_out=True)
