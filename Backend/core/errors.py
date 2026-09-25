"""Domain exceptions, translated to HTTP in exactly one place.

A service should state WHAT went wrong in domain terms — «немає на складі»,
«зміну вже вивантажено» — not which HTTP status the current transport
prefers. One handler in main.py maps these onto responses; the `detail` is
Ukrainian because the person who reads it is a foreman or a storekeeper.

Raising HTTPException remains valid in code not yet converted; the rule for
new code and for anything being refactored is: domain condition → DomainError
subclass. IntegrityError keeps its own central handler (CONSTRAINT_MESSAGES),
which covers the rules the schema itself enforces (invariant 9).
"""


class DomainError(Exception):
    """Base for every error a user can be told about in one sentence.

    `code` is the same refusal said again for the panel rather than the person:
    a short ASCII tag the frontend can branch on. It exists because the
    alternative is what the registration form used to do — read the Ukrainian
    sentence and look for a substring in it, which turns every wording fix into
    a silent behaviour change. Optional, and it stays optional: most refusals
    are read only by a human, and inventing a tag for each of them would be
    vocabulary nobody uses.
    """

    status_code = 400

    def __init__(self, detail: str, code: str | None = None):
        self.detail = detail
        self.code = code
        super().__init__(detail)


class NotFoundError(DomainError):
    """The thing addressed does not exist (deleted, mistyped, never created)."""

    status_code = 404


class ValidationError(DomainError):
    """The request is well-formed but the values make no business sense."""

    status_code = 422


class ForbiddenError(DomainError):
    """The caller is who they say they are and still may not do this.

    Distinct from ValidationError on purpose: refusing to hand out a right the
    caller does not hold is a decision, not a malformed payload, and a 422 would
    invite the client to correct the fields and try again.
    """

    status_code = 403


class ConflictError(DomainError):
    """The request collides with existing state (duplicate, taken, busy)."""

    status_code = 409


class TooSoonError(DomainError):
    """The same act was done moments ago, and repeating it would only repeat
    a message somebody has already read.

    429 rather than 409: nothing collides, the caller is early. The sentence
    says how long ago the first one went («Р-23»'s conflict notice).
    """

    status_code = 429


class InsufficientStockError(ConflictError):
    """The warehouse cannot cover the requested amount."""


class ShiftStateError(ConflictError):
    """The shift's status forbids the operation (closed, exported)."""


class AttendanceLockedError(ConflictError):
    """The director settled this worker's day; a foreman may not rewrite it.

    Not a ShiftStateError: the shift is open and everything else in it is still
    the foreman's to edit. Exactly one worker's mark is out of reach, and saying
    so plainly is the difference between a rule and a panel that looks broken —
    which is precisely how the unguarded version of this failed.
    """
