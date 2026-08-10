"""Domain exceptions, translated to HTTP in exactly one place.

A service should state WHAT went wrong in domain terms — «недостатньо на
складі», «зміну вже вивантажено» — not which HTTP status the current transport
prefers. One handler in main.py maps these onto responses; the `detail` is
Ukrainian because the person who reads it is a foreman or a storekeeper.

Raising HTTPException remains valid in code not yet converted; the rule for
new code and for anything being refactored is: domain condition → DomainError
subclass. IntegrityError keeps its own central handler (CONSTRAINT_MESSAGES),
which covers the rules the schema itself enforces (invariant 9).
"""


class DomainError(Exception):
    """Base for every error a user can be told about in one sentence."""

    status_code = 400

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(detail)


class NotFoundError(DomainError):
    """The thing addressed does not exist (deleted, mistyped, never created)."""

    status_code = 404


class ValidationError(DomainError):
    """The request is well-formed but the values make no business sense."""

    status_code = 422


class ConflictError(DomainError):
    """The request collides with existing state (duplicate, taken, busy)."""

    status_code = 409


class InsufficientStockError(ConflictError):
    """The warehouse cannot cover the requested amount."""


class ShiftStateError(ConflictError):
    """The shift's status forbids the operation (closed, exported)."""
