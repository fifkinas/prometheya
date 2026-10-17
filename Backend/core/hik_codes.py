"""Pure: how a worker is named in the Hik-Connect portal («ХК-1»).

Two facts the portal needs that the ERP does not store as such:

  * **The identifier** («Идентификатор»). Where the caller may set it -- the
    portal's Excel import does; whether the API does is «ХК-2»'s to read -- it is
    set once and never again, so it has to be built from the one key of a person
    that cannot change either: `workers.id`. The payroll number can be
    edited (`docs/auth.md`, «Changing a payroll number ends the sessions it
    named»), and a code built from it would leave the portal pointing at a number
    nobody holds. `E` + the id zero-padded to seven digits -- `E0000123` -- reads
    apart from the portal's own `Prs0000001`, so a glance at the list says which
    rows the ERP made. The mapping lives in `hik_persons`. One reader parses a
    code back into an id, and only once per person: the linking pass adopting a
    person somebody imported into the portal with the ERP's own code (amendment
    A, 17.10.2026 -- the Excel bridge). `HIK_CODE_PATTERN` and `code_for` are
    built from the same two constants, so the code the sync writes and the code
    it recognises can never drift apart. The row's identity in the portal is
    the platform's own person id beside it (amendment B): a platform that
    generates its own codes gets its code stored as it generated it.
  * **The name in two halves.** The ERP keeps one `full_name` --
    «Прізвище Ім'я [По батькові]» (registration enforces two words at least, and
    the people sort is by the first word) -- while the portal asks for a family
    and a given name. The surname is the first word, the given name the second,
    and the patronymic is dropped: the owner on 17.10.2026, seeing a patronymic
    in the portal's given-name field, would not have it there (amendment E). A
    hyphenated surname is one word. A legacy one-word name goes whole into the
    given name: which half a single word is cannot be told from it, so it is
    sent whole rather than guessed at.

No database, no I/O: the reconciler, its dry run and the tests call these as
arithmetic.
"""

import re

# The seven states of a `hik_persons` row, in the order the card counts them.
# `ck_hik_persons_status` in the migration is the database's copy, and
# `tests/test_hik_codes.py` keeps the two equal.
#   pending  -- a change is owed (a new row, or a person the portal lost)
#   active   -- in the portal with access
#   revoked  -- in the portal, access removed (archived, not started, partner)
#   failed   -- the last attempt was refused; `last_error` says why
#   foreign  -- a portal person the ERP does not know
#   ignored  -- a foreign person the owner marked «Ігнорувати»
#   absent   -- the ERP knows the person, the portal no longer has them
STATUSES: tuple[str, ...] = (
    "pending",
    "active",
    "revoked",
    "failed",
    "foreign",
    "ignored",
    "absent",
)

CODE_PREFIX = "E"
CODE_DIGITS = 7

# What a code the ERP made looks like, today `^E[0-9]{7}$` -- ASCII digits, not
# `\d`, which would also take an Arabic-Indic seven. If the portal's import ever
# forces another format, the two constants above change and this follows.
HIK_CODE_PATTERN = re.compile(rf"^{re.escape(CODE_PREFIX)}([0-9]{{{CODE_DIGITS}}})$")


def code_for(worker_id: int) -> str:
    """The portal identifier of a person the ERP creates: `E0000123`."""
    if worker_id <= 0:
        raise ValueError(f"worker id must be positive, got {worker_id}")
    return f"{CODE_PREFIX}{worker_id:0{CODE_DIGITS}d}"


def worker_id_of(code: str) -> int | None:
    """The `workers.id` an ERP-shaped code names, or None for any other code.

    Only the shape is checked here; whether that worker exists is the caller's
    question. `E0000000` names nobody, since ids start at 1.
    """
    match = HIK_CODE_PATTERN.match(code.strip())
    if match is None:
        return None
    worker_id = int(match.group(1))
    return worker_id if worker_id > 0 else None


def split_name(full_name: str) -> tuple[str, str]:
    """`(surname, given name)` for the portal, from the ERP's one name.

    Word one and word two; a third word and on -- the patronymic -- is dropped.
    Whitespace is collapsed first, as registration does, so a double space or a
    tab typed years ago does not become an empty given name. One word gives
    `("", word)`; an empty name gives `("", "")`, which the caller refuses to send.
    """
    words = full_name.split()
    if not words:
        return "", ""
    if len(words) == 1:
        return "", words[0]
    return words[0], words[1]


def joined(surname: str, given: str) -> str:
    """The two halves as one name: «Прізвище Ім'я».

    What `hik_persons.synced_name` keeps and what a portal with a single name
    field is sent. Each half is one word now, so a space says where they met.
    """
    return " ".join(part for part in (surname.strip(), given.strip()) if part)
