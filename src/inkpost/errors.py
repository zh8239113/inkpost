"""Errors that are safe to return to an MCP client."""


class InkpostError(Exception):
    """Base error. ``message`` must never contain credentials."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigError(InkpostError):
    """Configuration is missing or invalid."""


class ValidationError(InkpostError):
    """Tool input failed validation."""


class PermissionDenied(InkpostError):
    """Account mode or feature flag does not allow the operation."""


class MailError(InkpostError):
    """IMAP or SMTP operation failed."""


class AuthFailed(MailError):
    """The server rejected the credentials. The message must not contain them."""


class ProbeExplanation(InkpostError):
    """A connectivity failure rewritten for the console, plus a scrubbed original."""

    def __init__(self, message: str, detail: str | None, *, auth_failed: bool) -> None:
        super().__init__(message)
        self.detail = detail
        self.auth_failed = auth_failed
