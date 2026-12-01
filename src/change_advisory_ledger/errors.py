"""Errors the ledger raises. Callers can catch LedgerError for all of them."""


class LedgerError(Exception):
    """Base for expected failures: bad input, illegal moves, refused controls."""


class InvalidTransition(LedgerError):
    """The change is not allowed to move from its current state to that one."""


class ApprovalRequired(LedgerError):
    """A CAB outcome or implementation did not have the votes it needs."""


class ChangeConflictError(LedgerError):
    """Scheduling would overlap another change or a freeze, with no exception."""

    def __init__(self, message: str):
        super().__init__(message)


class CloseBlocked(LedgerError):
    """A failed change cannot close until a failed_change incident is linked."""


class NotFound(LedgerError):
    """No change, incident, or configuration item with that id."""


class ValidationError(LedgerError):
    """The input itself is wrong: missing field, bad time, duplicate id."""
