"""Errors an action can end with. The API turns them into a JSON answer with the HTTP status given here."""

from __future__ import annotations


class ActionError(Exception):
    status = 400

    def __init__(self, message: str, **extra) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra


class BadRequest(ActionError):
    status = 400


class NotFound(ActionError):
    status = 404


class Refused(ActionError):
    """The action is valid but the current state does not allow it (for example killing the last worker)."""
    status = 409


class Busy(ActionError):
    status = 409


class Unavailable(ActionError):
    status = 503


class RateLimited(ActionError):
    """Too many of one action: carries retry_after_s, which the API also sends as Retry-After."""
    status = 429


class UpstreamError(Exception):
    def __init__(self, status: int, body) -> None:
        super().__init__(f"upstream answered {status}")
        self.status = status
        self.body = body
